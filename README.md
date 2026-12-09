<div align="center">

<img src="docs/logo图/小柴logo.svg" width="96" alt="小柴 logo" />

# 小柴 XIAOCHAI

**AI 智能记账与人生选择助手**

一个基于 AnyClaw Agent 基座开发的个人财务管理智能体：自然语言记账、拍照识别小票、账本管理、消费分析、预算管理、储蓄计划、人生选择模拟。所有统计与建议均来自本地账本的真实数据。

Python 3.10+ · LangGraph · FastAPI · React + TypeScript · SQLite · 智谱 GLM

</div>

---

## 一、项目简介

「小柴」是一个能真正干活的个人财务 Agent，不是聊天壳子。用户说一句「今天午饭花了 35 元」，小柴会调用记账工具把这笔收支写进 SQLite 账本；上传一张小票照片，视觉模型会提取金额、商户、日期和分类作为候选，**必须经用户确认后才入账**。

财务总览、分类占比、月度趋势、预算执行率、储蓄进度、消费习惯解读等所有数字，都由后端直接查账本计算得出，不依赖模型心算，也不使用任何演示数据。

Agent 侧采用「模型负责理解与表达、规则负责计算与落库」的分工：金额、日期、统计口径由 Python 严格控制，大模型只做意图识别、字段抽取和结果解释。

---

## 二、核心功能

### 1. 智能记账

- **文字记账**：理解自然语言中的金额、日期、收支方向、商户和分类，例如「昨天打车花了 28 块」「刚收到兼职工资 2000 元」。
- **语音记账**：点击输入框旁的麦克风即可直接说话（如「昨天午饭花了 35 元」），由浏览器原生语音识别转写成文字后填入输入框，核对无误再发送。使用 Chrome / Edge 效果最佳；浏览器不支持或识别失败时会明确提示改用文字输入，**不假装识别**。转写文本与文字输入走完全相同的对话与记账流程。
- **拍照记账**：上传小票或支付截图，由智谱 GLM-4.6V 识别金额、商户、日期、分类。识别结果只作为候选展示，用户可修改后再确认入账，**绝不自动写库**。
- **退款识别**：视觉模型会识别两类退款流水并默认跳过入账——① 截图是一笔「支出（已退款）」；② 截图是商家退款到账的「收入」。候选区给出醒目的跳过提示，用户确认后不写入账本，避免退款被误记成新的收支。
- **查改删一体**：支持按时间、分类、商户查询账目，以及修改、删除记录。

### 2. 账本明细

独立页面展示全部流水，支持条件筛选与分页，可直接新增、编辑、删除账目。顶部提供「拍照记账」入口，走完整的「上传 → 识别候选 → 人工核对 → 确认入账」流程。

### 3. 财务总览

按当前月份汇总收入、支出与结余，展示分类占比和月度趋势，并给出基于真实账本数据的「小柴综合建议」。支出采用**净支出口径**（支出 − 已退款），退款流水可独立记录并关联原交易，账本可追溯到每一笔退款过程。

### 4. 消费分析

- 分类支出占比、近月趋势图
- 智能解读：消费习惯、异常支出、结构性观察
- 异常判定采用均值 + 2 倍标准差且超过 1.5 倍均值，消费习惯观察需 >= 5 笔样本，避免小样本误报

### 5. 预算管理

按月设置总预算与分类预算，实时计算已用金额、剩余额度和执行率；达到 80% 标记提醒，超过 100% 标记超支。

### 6. 储蓄计划

创建储蓄目标、记录存入金额，按「有记录的月份数」计算月均结余并给出可达性建议。

### 7. 人生选择模拟

独立板块 + 对话双入口，用于回答「要在 X 个月内攒到 Y 元，现实吗」这类通用目标问题（不写死旅行、租房或大额消费）。

- **数据**：默认从账本派生近 3 个月收支作为参考值，可手动补充储蓄、月收入、必要支出、最低现金储备；资料存放在独立的 `financial_profiles` 表，**不写入账本流水**。
- **确定性计算**：程序按固定公式算，模型只解释结果、不替用户决定。月结余 = 月收入 − 必要支出；可用储蓄 = 当前储蓄 − 最低现金储备；缺口 = max(0, 目标金额 − 可用储蓄)；每月所需 = 缺口 ÷ 月数；其他目标月支出与预期大额支出会并入结余计算。
- **三方案对比**：A 按目标期限平均储蓄、B 延后目标时间、C 降低目标预算，各自给出所需金额/月数与前提假设。
- **缺失追问**：关键字段不足时返回缺失项与追问话术，不臆测、不编数字。
- **可解释**：结果附带计算依据、公式、假设与风险，并明确「不构成专业财务建议」。

### 8. 对话式交互

SSE 流式输出、工具调用卡片、高风险操作权限确认弹窗、多会话管理与历史恢复。所有会话通过 checkpoint 持久化，进程重启后可继续。

---

## 三、技术架构

| 层 | 实现 |
|---|---|
| 前端 | React + TypeScript + Vite，六个财务页面（含人生模拟）+ 对话界面 |
| 服务层 | FastAPI，SSE 流式响应，REST 财务接口 |
| Agent 内核 | AnyClaw（LangGraph 显式图：prepare_context → agent → permission_gate → tools） |
| 工具层 | `@tool` 自动发现注册，三级权限（always / ask / never）+ 审计 |
| 模型 | 智谱 `glm-4.6v`（付费资源包），主对话与图片识别统一使用，经 OpenAI 兼容通道调用 |
| 数据层 | SQLite（`data/finance.sqlite`），金额统一以「分」存储 |
| 安全 | API Key 仅服务端 `.env` 读取，前端零密钥；文件写入限定沙箱 |

> 主对话与图片识别共用 `glm-4.6v`、同一把 `ZHIPU_APIKEY`。该模型已验证支持文本对话、工具调用（`bind_tools`）与流式输出，可完整承担 ReAct Agent 主链路；`config/model.yaml.flash-backup` 保留了早期免费模型的配置，需要时可回滚。

---

## 四、项目结构

```
xiaochai/
├── core/                   # Agent 内核（图、事件、Harness 护栏）
├── tools/                  # 工具
│   ├── finance.py          # 21 个财务工具（记账/统计/预算/储蓄/建议/识别/退款/人生模拟）
│   ├── fs.py  search.py  shell.py
├── utils/
│   ├── finance_store.py    # 账本数据层：CRUD、统计、预算、储蓄、分析、建议、人生模拟
│   └── receipt_ocr.py      # 小票识别（GLM-4.6V，只返回候选）
├── server/                 # FastAPI 应用与路由
├── model/factory.py        # 多 provider 模型工厂（含视觉通道）
├── config/                 # 模型、权限、提示词、技能等 YAML 配置
├── prompt/system_prompt.txt# 小柴的人设与业务规则
├── cli/                    # 终端界面
├── web/src/                # 前端源码
│   └── components/         # 总览 / 账本 / 分析 / 预算 / 储蓄 / 人生模拟 / 对话
├── tests/                  # 内核与财务模块单元测试
├── data/                   # SQLite 账本（首次运行自动建表）
├── .env.example            # 环境变量模板
├── requirements.txt
└── pyproject.toml
```

---

## 五、运行方式

### 1. 环境要求

- Python >= 3.10
- Node.js >= 18（仅前端需要）

### 2. 安装依赖

```bash
cd xiaochai
pip install -e ".[dev,web,mcp,gemini]"
# 国内镜像：pip install -i https://mirrors.aliyun.com/pypi/simple/ -e ".[dev,web,mcp,gemini]"
```

### 3. 配置 API Key

```bash
cp .env.example .env
```

编辑 `.env`，填入智谱 Key（主模型与视觉模型共用一把）：

```
ZHIPU_APIKEY=你的智谱APIKey
```

其它 provider 的 Key 仅在切换模型时需要。

### 4. 启动后端

```bash
anyclaw web --port 8000
```

接口地址：`http://127.0.0.1:8000`，API 文档：`http://127.0.0.1:8000/docs`

### 5. 启动前端

```bash
cd web
npm install
npm run dev
```

浏览器打开 `http://localhost:5173`，前端会把 `/api` 请求代理到 8000 端口。

### 6. 运行测试

```bash
pytest -q
```

测试使用 fake model，无需 API Key；覆盖账本 CRUD、统计口径、退款识别、预算状态、储蓄计算、消费分析、建议生成、权限拦截，以及人生模拟的确定性计算、缺失字段追问、三方案对比、最低现金储备约束与财务资料 CRUD。

---

## 六、财务工具清单

| 工具 | 作用 |
|---|---|
| `add_transaction` | 新增收入/支出记录 |
| `query_transactions` | 按条件查询账目 |
| `update_transaction` / `delete_transaction` | 修改 / 删除账目 |
| `get_finance_summary` | 月度收支汇总 |
| `get_spending_insights` | 消费习惯与异常支出分析 |
| `get_financial_advice` | 聚合账本、预算、储蓄生成综合建议 |
| `recognize_receipt` | 小票图片识别（返回候选，不自动入账；识别到退款流水默认跳过） |
| `get_refund_detail` | 查询某笔原交易的退款明细与净支出 |
| `match_refund` | 为退款匹配可能关联的原交易候选 |
| `set_budget` / `get_budget_status` / `delete_budget` | 预算设置、状态查询、删除 |
| `create_savings_goal` / `list_savings_goals` | 储蓄目标创建与查询 |
| `add_savings_deposit` / `get_savings_advice` / `delete_savings_goal` | 存入、建议、删除 |
| `get_financial_profile` / `save_financial_profile` | 读取 / 保存人生模拟用的财务资料（与账本流水隔离） |
| `simulate_decision` | 确定性人生模拟：可行性、三方案对比、计算依据与风险提示 |

工具统一返回带 `ok` 字段的 JSON；写操作按 `config/permissions.yaml` 走权限策略，敏感操作弹出确认框。

---

## 七、数据说明

- 账本数据保存在 `data/finance.sqlite`，金额字段统一以「分」存储，展示层转换为元，避免浮点误差。
- 所有建表语句使用 `CREATE TABLE IF NOT EXISTS`，首次运行自动初始化，无需手工导入。
- 本项目交付包中**不含任何真实账本数据和 API Key**，开发者需自行配置后使用。
- 人生模拟的财务资料保存在 `financial_profiles` 表（单用户本地 profile），与账本流水完全隔离，模拟计算不产生任何交易记录。
- 会话与 checkpoint 保存在 `memory/checkpoints.sqlite`，进程重启后可恢复。

---

## 八、关于底座

本项目构建在 AnyClaw Agent 基座之上，复用了其 LangGraph 推理循环、Harness 权限护栏、会话持久化和 CLI/Web 双端能力。基座本身的架构说明与扩展指南见 [`README-AnyClaw基座.md`](README-AnyClaw基座.md)。

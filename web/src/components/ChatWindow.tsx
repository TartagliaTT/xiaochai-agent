import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import type { ChatItem } from "../types";
import ToolCallCard from "./ToolCallCard";
import ShibaLogo from "./ShibaLogo";

// ---- Web Speech API 类型声明（TS 标准库未收录，按浏览器实际接口声明） ----
interface SpeechAlternative {
  transcript: string;
  confidence: number;
}
interface SpeechResult {
  isFinal: boolean;
  length: number;
  [index: number]: SpeechAlternative;
}
interface SpeechResultList {
  length: number;
  [index: number]: SpeechResult;
}
interface SpeechResultEvent extends Event {
  resultIndex: number;
  results: SpeechResultList;
}
interface SpeechErrorEvent extends Event {
  error: string;
  message: string;
}
interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  start(): void;
  stop(): void;
  abort(): void;
  onstart: (() => void) | null;
  onresult: ((event: SpeechResultEvent) => void) | null;
  onerror: ((event: SpeechErrorEvent) => void) | null;
  onend: (() => void) | null;
}
type SpeechRecognitionCtor = new () => SpeechRecognitionLike;
interface SpeechWindow extends Window {
  SpeechRecognition?: SpeechRecognitionCtor;
  webkitSpeechRecognition?: SpeechRecognitionCtor;
}

function getSpeechRecognitionCtor(): SpeechRecognitionCtor | null {
  const w = window as SpeechWindow;
  return w.SpeechRecognition || w.webkitSpeechRecognition || null;
}

const suggestions = [
  {
    icon: "✦",
    title: "记一笔日常支出",
    description: "快速记录今天的消费",
    prompt: "帮我记一笔今天的支出：",
  },
  {
    icon: "◷",
    title: "查看我的消费",
    description: "了解最近的钱花在哪里",
    prompt: "帮我查看最近的消费记录。",
  },
  {
    icon: "↗",
    title: "分析消费习惯",
    description: "发现消费规律与优化空间",
    prompt: "我想分析自己的消费习惯。",
  },
  {
    icon: "◎",
    title: "制定储蓄计划",
    description: "为目标制定合理的储蓄方案",
    prompt: "帮我制定一个储蓄计划。",
  },
];

export default function ChatWindow({
  items,
  running,
  disabled,
  onSend,
}: {
  items: ChatItem[];
  running: boolean;
  disabled: boolean;
  onSend: (text: string) => void;
}) {
  const [input, setInput] = useState("");
  const bottomRef = useRef<HTMLDivElement>(null);

  // 语音输入：仅使用浏览器原生 Web Speech API，不支持则明确禁用，不假装识别
  const speechSupported = getSpeechRecognitionCtor() !== null;
  const [listening, setListening] = useState(false);
  const [speechHint, setSpeechHint] = useState<string | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const finalTranscriptRef = useRef("");
  const baseInputRef = useRef("");
  // 结束后自动停止，避免组件卸载时麦克风仍占用
  useEffect(() => {
    return () => {
      recognitionRef.current?.abort();
      recognitionRef.current = null;
    };
  }, []);

  const stopListening = () => {
    try {
      recognitionRef.current?.stop();
    } catch {
      // stop() 在未启动时可能抛错，忽略
    }
    setListening(false);
  };

  const toggleListening = () => {
    if (listening) {
      stopListening();
      return;
    }
    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) {
      setSpeechHint("当前浏览器不支持语音输入，请改用文字输入。");
      return;
    }
    setSpeechHint(null);
    finalTranscriptRef.current = "";
    baseInputRef.current = input.trim();
    try {
      const rec = new Ctor();
      rec.lang = "zh-CN";
      rec.continuous = false;
      rec.interimResults = true;
      rec.maxAlternatives = 1;

      rec.onstart = () => {
        setListening(true);
        setSpeechHint("正在聆听…请对着麦克风说话");
      };
      rec.onresult = (event) => {
        let interim = "";
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const result = event.results[i];
          const text = result[0]?.transcript ?? "";
          if (result.isFinal) finalTranscriptRef.current += text;
          else interim += text;
        }
        // 每帧基于录音前的原始文本重算，避免临时文本被重复追加
        const next = (finalTranscriptRef.current + interim).trim();
        const base = baseInputRef.current;
        setInput(base ? `${base} ${next}` : next);
      };
      rec.onerror = (event) => {
        setListening(false);
        const messages: Record<string, string> = {
          "not-allowed": "麦克风权限被拒绝，请在浏览器设置中允许后重试。",
          "service-not-allowed": "浏览器拒绝了语音服务，请检查麦克风权限。",
          "no-speech": "没有听到声音，请靠近麦克风再试一次。",
          "audio-capture": "未检测到麦克风设备，请检查设备后重试。",
          network: "语音识别服务连接失败，请改用文字输入。",
        };
        setSpeechHint(messages[event.error] || `语音识别失败（${event.error}），请改用文字输入。`);
      };
      rec.onend = () => {
        setListening(false);
        setSpeechHint((prev) => (prev && prev.startsWith("正在聆听") ? null : prev));
      };

      recognitionRef.current = rec;
      rec.start();
    } catch {
      setListening(false);
      setSpeechHint("无法启动语音输入，请改用文字输入。");
    }
  };

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [items]);

  const submit = () => {
    const text = input.trim();
    if (!text || running || disabled) return;
    setInput("");
    onSend(text);
  };

  const sendSuggestion = (prompt: string) => {
    if (running || disabled) return;
    onSend(prompt);
  };

  const isWelcome = items.length === 0;

  return (
    <div className={`chat ${isWelcome ? "chat-welcome" : ""}`}>
      <div className="chat-scroll">
        {isWelcome ? (
          <div className="welcome-content">
            <div className="welcome-decoration">✧</div>
            <div className="welcome-avatar"><ShibaLogo /></div>
            <div className="welcome-eyebrow">YOUR PERSONAL FINANCE ASSISTANT</div>
            <h1 className="welcome-title">
              你好，我是小柴<span>。</span>
            </h1>
            <p className="welcome-description">
              很高兴陪你一起管理每一笔收支。
              <br />
              从日常记账到消费分析，让每一份努力都看得见。
            </p>

            <div className="welcome-section-title">今天想从哪里开始？</div>
            <div className="suggestion-grid">
              {suggestions.map((item) => (
                <button
                  key={item.title}
                  className="suggestion-card"
                  disabled={disabled || running}
                  onClick={() => sendSuggestion(item.prompt)}
                >
                  <span className="suggestion-icon">{item.icon}</span>
                  <span className="suggestion-title">{item.title}</span>
                  <span className="suggestion-description">{item.description}</span>
                  <span className="suggestion-arrow">↗</span>
                </button>
              ))}
            </div>

            <div className="welcome-tip">
              <span>✦</span>
              你可以直接告诉我发生了什么，我来帮你整理账目。
            </div>
          </div>
        ) : (
          <div className="messages-container">
            {items.map((it) => {
              if (it.kind === "user") {
                return (
                  <div key={it.id} className="msg msg-user">
                    <div className="msg-role">我</div>
                    <div className="msg-body">{it.content}</div>
                  </div>
                );
              }
              if (it.kind === "assistant") {
                return (
                  <div key={it.id} className="msg msg-assistant">
                    <div className="msg-role">
                      <span className="assistant-avatar"><ShibaLogo /></span>
                      小柴
                    </div>
                    <div className="msg-body markdown">
                      <ReactMarkdown>
                        {it.content || (it.streaming ? "…" : "")}
                      </ReactMarkdown>
                    </div>
                  </div>
                );
              }
              if (it.kind === "tool") {
                return <ToolCallCard key={it.id} item={it} />;
              }
              return (
                <div key={it.id} className="msg-system">
                  {it.content}
                </div>
              );
            })}
            {running && <div className="running-hint">小柴正在思考…</div>}
            <div ref={bottomRef} />
          </div>
        )}
      </div>

      <div className="input-area">
        <div className="input-bar">
          <textarea
            value={input}
            placeholder={
              disabled
                ? "请先新建一个会话"
                : "记一笔账、问一个问题，或者聊聊你的财务计划……"
            }
            disabled={disabled || running}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
            rows={2}
          />
          <button
            type="button"
            className={`mic-btn${listening ? " mic-listening" : ""}`}
            onClick={toggleListening}
            disabled={disabled || running || !speechSupported}
            title={
              !speechSupported
                ? "当前浏览器不支持语音输入（建议使用 Chrome 或 Edge）"
                : listening
                  ? "点击停止录音"
                  : "点击开始语音输入"
            }
            aria-label={listening ? "停止语音输入" : "开始语音输入"}
          >
            {listening ? "■" : "🎤"}
          </button>
          <button
            className="btn btn-primary send-btn"
            onClick={submit}
            disabled={disabled || running || !input.trim()}
          >
            发送 <span>↑</span>
          </button>
        </div>
        {speechHint && (
          <div className={`speech-hint${listening ? " speech-hint-active" : ""}`}>
            {speechHint}
          </div>
        )}
        <div className="input-caption">
          {speechSupported
            ? "点击麦克风可直接说话记账，识别后请核对内容再发送"
            : "当前浏览器不支持语音输入，请用文字输入或更换 Chrome / Edge"}
        </div>
      </div>
    </div>
  );
}

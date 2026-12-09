/** 小柴的品牌头像：简约扁平风格柴犬正脸，自适应容器尺寸。 */
export default function ShibaLogo({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 100 100"
      xmlns="http://www.w3.org/2000/svg"
      role="img"
      aria-label="小柴"
    >
      {/* 耳朵 */}
      <path d="M20 42 L16 12 L45 31 Z" fill="#D9873F" />
      <path d="M80 42 L84 12 L55 31 Z" fill="#D9873F" />
      <path d="M25 38 L22 21 L40 32 Z" fill="#F3C6A0" />
      <path d="M75 38 L78 21 L60 32 Z" fill="#F3C6A0" />

      {/* 脸部底色 */}
      <path
        d="M50 24 C72 24 86 40 84 62 C82 82 68 93 50 93 C32 93 18 82 16 62 C14 40 28 24 50 24 Z"
        fill="#EBA45C"
      />

      {/* 白色口鼻与脸颊 */}
      <path
        d="M50 53 C66 53 77 61 77 72 C77 84 65 93 50 93 C35 93 23 84 23 72 C23 61 34 53 50 53 Z"
        fill="#FFF6E8"
      />

      {/* 眉斑 */}
      <ellipse cx="36" cy="49" rx="4.2" ry="3" fill="#FFF6E8" />
      <ellipse cx="64" cy="49" rx="4.2" ry="3" fill="#FFF6E8" />

      {/* 眼睛 */}
      <circle cx="36" cy="58" r="4.3" fill="#3D2B1F" />
      <circle cx="64" cy="58" r="4.3" fill="#3D2B1F" />
      <circle cx="37.4" cy="56.6" r="1.4" fill="#FFFFFF" />
      <circle cx="65.4" cy="56.6" r="1.4" fill="#FFFFFF" />

      {/* 腮红 */}
      <ellipse cx="27" cy="70" rx="5" ry="3" fill="#F4A98E" opacity="0.5" />
      <ellipse cx="73" cy="70" rx="5" ry="3" fill="#F4A98E" opacity="0.5" />

      {/* 鼻子 */}
      <path d="M44 70 Q50 68 56 70 Q56 76 50 78 Q44 76 44 70 Z" fill="#3D2B1F" />

      {/* 微笑嘴 */}
      <path
        d="M50 78 L50 82 M50 82 C46 87 40 86 38 82 M50 82 C54 87 60 86 62 82"
        fill="none"
        stroke="#3D2B1F"
        strokeWidth="2.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

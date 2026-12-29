import { useId } from 'react'

/** PIOS logo: a hexagon frame around an isometric cube. */
export function BrandMark({ size = 42 }: { size?: number }) {
  const id = useId().replace(/:/g, '')
  return <svg className="brand-mark" width={size} height={size} viewBox="0 0 64 64" aria-hidden="true">
    <defs>
      <linearGradient id={`${id}-frame`} x1="0" y1="0" x2="1" y2="1">
        <stop offset="0%" stopColor="#67e8f9" />
        <stop offset="100%" stopColor="#7c3aed" />
      </linearGradient>
      <linearGradient id={`${id}-top`} x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stopColor="#bae6fd" />
        <stop offset="100%" stopColor="#60a5fa" />
      </linearGradient>
      <filter id={`${id}-glow`} x="-30%" y="-30%" width="160%" height="160%">
        <feGaussianBlur stdDeviation="1.6" result="blur" />
        <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
      </filter>
    </defs>
    <g filter={`url(#${id}-glow)`}>
      <path d="M32 4 56 18v28L32 60 8 46V18Z" fill="rgba(37,99,235,.12)" stroke={`url(#${id}-frame)`} strokeWidth="3" strokeLinejoin="round" />
      <path d="M32 17 45 24.5 32 32 19 24.5Z" fill={`url(#${id}-top)`} />
      <path d="M19 24.5 32 32v15l-13-7.5Z" fill="#3b82f6" />
      <path d="M45 24.5 32 32v15l13-7.5Z" fill="#1d4ed8" />
      <path d="M32 17 45 24.5v15L32 47 19 39.5v-15Z" fill="none" stroke="#dbeafe" strokeOpacity=".55" strokeWidth="1" strokeLinejoin="round" />
    </g>
  </svg>
}

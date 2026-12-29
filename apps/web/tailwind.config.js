/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: { extend: { colors: { canvas: '#111318', panel: '#1b1e27', muted: '#9298a6', line: '#2b2e39', accent: '#1488ff' }, boxShadow: { glow: '0 12px 44px rgba(0,0,0,.28)' } } },
  plugins: [],
}

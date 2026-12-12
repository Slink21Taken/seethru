import { useState } from 'react'
import Icon from './Icon'

// Dark is the default, always. Light is an opt-in, persisted in localStorage.
// index.html applies the stored choice before first paint (no flash).
const KEY = 'sentinel-theme'
const META = { dark: '#0a0b14', light: '#f5f4fb' }

const current = () => (document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark')

export default function ThemeToggle() {
  const [theme, setTheme] = useState(current)
  const isLight = theme === 'light'

  const toggle = () => {
    const next = isLight ? 'dark' : 'light'
    document.documentElement.setAttribute('data-theme', next)
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', META[next])
    try {
      localStorage.setItem(KEY, next)
    } catch {
      /* storage blocked: the choice just lasts for this session */
    }
    setTheme(next)
  }

  return (
    <button
      type="button"
      className="icon-btn theme-toggle"
      role="switch"
      aria-checked={isLight}
      aria-label="Light theme"
      title={isLight ? 'Switch to dark theme' : 'Switch to light theme'}
      onClick={toggle}
    >
      <Icon name={isLight ? 'sun' : 'moon'} size={18} />
    </button>
  )
}

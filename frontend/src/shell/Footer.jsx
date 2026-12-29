import { hrefOf, NAV } from './routes'

export default function Footer({ onNavigate }) {
  return (
    <footer className="site-footer">
      <p className="site-footer-note">
        Seethru never calls anything safe. A score counts warning signs found today, and an owner can change the rules tomorrow.
        This is a prototype and not financial advice.
      </p>
      <nav aria-label="Footer">
        <ul>
          {NAV.map((r) => (
            <li key={r.id}>
              <a href={hrefOf(r.id)} onClick={(e) => onNavigate(r.id, e)}>
                {r.label}
              </a>
            </li>
          ))}
        </ul>
      </nav>
    </footer>
  )
}

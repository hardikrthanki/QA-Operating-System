import ReactDOM from 'react-dom/client'
import App from './App'
import './styles/tokens.css'
import './styles.css'
import './profile.css'
import './styles/pios.css'
import './styles/theme.css'
import './styles/home.css'
import './styles/nebula.css'
import './styles/neon.css'
import './styles/cosmos.css'
import './styles/uat.css'
import './styles/uattest.css'
import './styles/tables.css'
import { watchStickyTables } from './lib/stickyTables'

watchStickyTables()

ReactDOM.createRoot(document.getElementById('root')!).render(
  <App />,
)

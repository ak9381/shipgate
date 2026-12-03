import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import './flow.css'
import App from './App.tsx'
import { apiUrl } from './api.ts'

// Prewarm: wake the instance and the Gemini text path now, so the first release is not the slow one.
// Fire and forget; the server warms at most once per 10 minutes.
void fetch(apiUrl('/api/v1/warm'), { method: 'POST', keepalive: true }).catch(() => undefined)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)

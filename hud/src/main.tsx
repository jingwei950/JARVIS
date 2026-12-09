import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './theme/theme.css';
import { applyTokens } from './theme/tokens';
import { connect } from './api/socket';
import App from './App';
import { useHud } from './store';
import { startAgentsDemo } from './agents/demo';

applyTokens();
// `?agents=demo` (or a build with VITE_AGENTS_DEMO=1) shows sample agents without Python.
if (new URLSearchParams(location.search).get('agents') === 'demo' || import.meta.env.VITE_AGENTS_DEMO === '1') {
  const pick = location.hash.slice(1);
  useHud.setState({ connected: true, state: 'standby', agentsLayout: (['orbit', 'lanes', 'satellites', 'deck'].includes(pick) ? pick : 'orbit') as 'orbit' });
  startAgentsDemo();
} else {
  connect();
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

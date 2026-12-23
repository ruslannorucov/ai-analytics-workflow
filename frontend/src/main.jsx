import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import '@xyflow/react/dist/style.css';
import './styles.css';
import Root from './Root';

try {
  localStorage.removeItem('accessCode'); // the shared code of the demo, before the logins
} catch {
  // no storage (private mode)
}

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <Root />
  </StrictMode>,
);

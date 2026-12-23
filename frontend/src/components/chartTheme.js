// Chart.js with the parts the app uses, and the colours every chart shares.

import {
  BarController, BarElement, CategoryScale, Chart, Filler, Legend, LinearScale, LineController, LineElement,
  PointElement, Tooltip,
} from 'chart.js';
import { useEffect, useState } from 'react';

Chart.register(
  BarController, BarElement, CategoryScale, Filler, Legend, LinearScale, LineController, LineElement, PointElement,
  Tooltip,
);

// The PDF's colours (backend/app/reports/charts.py) and their dark-mode steps. Both sets
// were checked with the dataviz palette validator (light and dark surface, every pair): colour-blind
// separation, lightness band, 3:1 contrast. The legend and axis labels carry identity too.
export const SERIES = {
  light: ['#0f7a50', '#f47230', '#257de0', '#631bba', '#be45a7'],
  dark: ['#1f9d6a', '#e76624', '#338ced', '#8d4eb1', '#eb4db6'],
};

/** The current theme, following <html data-theme> as the theme switch changes it. */
export function useThemeName() {
  const read = () => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light');
  const [theme, setTheme] = useState(read);
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(read()));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => observer.disconnect();
  }, []);
  return theme;
}

export const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export { Chart };

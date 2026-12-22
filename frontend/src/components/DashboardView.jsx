import { useMemo, useState } from 'react';

import {
  amount, bars, changeText, changeTone, headline, longDay, neighbours, scopeItems, scopeNumbers, shortDay,
} from '../state/dashboard';
import DashboardChart from './DashboardChart';
import { AlertIcon, CheckIcon, ChevronIcon } from './icons';
import { Notice } from './Notice';
import QueryBlock from './QueryBlock';

/** The small line under a title: its parts as sentences ("AZN. Before discounts."). */
const sentences = (...parts) => parts.filter(Boolean).map((p) => (p.endsWith('.') ? p : `${p}.`)).join(' ');
/** "Usual Monday" inside a sentence. */
const lower = (text) => text.charAt(0).toLowerCase() + text.slice(1);

/** One day of a dashboard: only its numbers, large. Everything comes from GET /dashboards/{id}. */
export default function DashboardView({ view, scope, onScope, onDay, loading }) {
  const { numbers } = view;
  const shown = scopeNumbers(numbers, scope);
  const usualName = `Usual ${numbers.weekday}`;
  const [main] = shown.kpis;
  const lines = shown.breakdowns.filter((b) => b.chart === 'line' && b.items.length > 0);
  const lists = shown.breakdowns.filter((b) => b.chart === 'hbar' && b.items.length > 0);
  return (
    <div className={`dash ${loading ? 'is-loading' : ''}`} aria-busy={loading}>
      <header className="dash-head">
        <div>
          <h2 className="dash-title">{view.title}</h2>
          <p className="dash-headline">{headline(numbers, shown)}</p>
        </div>
        <DayPicker view={view} onDay={onDay} />
      </header>

      {view.notice && <Notice tone="wait">{view.notice}</Notice>}
      {numbers.missing.length > 0 && (
        <Notice tone="wait">
          No sales arrived from {numbers.missing.join(', ')}. The comparison leaves {numbers.missing.length > 1 ? 'them' : 'it'} out.
        </Notice>
      )}
      {numbers.not_compared.length > 0 && (
        <Notice tone="muted">
          {numbers.not_compared.join(', ')}: too few earlier days to compare. Counted in the totals, not in the change.
        </Notice>
      )}

      <div className="dash-filter" role="group" aria-label={view.scope_label}>
        {numbers.scopes.map((item) => (
          <button type="button" key={item.label} className="dash-scope" aria-pressed={item === shown} onClick={() => onScope(item.name)}>
            {item.label}
          </button>
        ))}
        <span className="muted small">
          {usualName}: the average of the last {numbers.usual_days.length} {numbers.weekday}s
        </span>
      </div>

      <section className="dash-kpis" aria-label="Key numbers">
        {shown.kpis.map((kpi) => (
          <Kpi key={kpi.name} kpi={kpi} />
        ))}
      </section>

      {shown.has_data ? (
        <>
          <div className="dash-row">
            <Trend scope={shown} title={numbers.trend_title} name={main.label} unit={main.unit} />
            {lines.map((part) => (
              <Hours key={part.name} part={part} where={shown.label} name={shortDay(numbers.day)} usualName={usualName} />
            ))}
          </div>
          <div className="dash-row is-three">
            <BarList title={`${main.label} by ${view.scope_label.toLowerCase()}`} unit={main.unit} items={scopeItems(numbers)}
              usualName={usualName} picked={shown.name} />
            {lists.map((part) => (
              <BarList key={part.name} title={part.title} note={part.note} unit={part.unit} items={part.items} usualName={usualName} />
            ))}
          </div>
        </>
      ) : (
        <section className="dash-card">
          <p>{shown.name ? `${shown.label} has` : 'There are'} no sales on {longDay(numbers.day)}. Choose another day or {view.scope_label.toLowerCase()}.</p>
        </section>
      )}

      <HowUpdated view={view} />
    </div>
  );
}

function DayPicker({ view, onDay }) {
  const { day } = view.numbers;
  const { previous, next } = neighbours(view);
  return (
    <div className="dash-days" role="group" aria-label="Day">
      <button type="button" className="icon-btn" aria-label="Previous day" disabled={!previous} onClick={() => onDay(previous)}>
        <ChevronIcon className="flip" />
      </button>
      <div className="dash-day" aria-live="polite">
        <b>{longDay(day)}</b>
        {day === view.latest_day ? (
          <span className="muted small">{day === view.expected_day ? 'Yesterday' : 'Latest day'}</span>
        ) : (
          <button type="button" className="link-btn small" onClick={() => onDay(null)}>
            Back to the latest day
          </button>
        )}
      </div>
      <button type="button" className="icon-btn" aria-label="Next day" disabled={!next}
        onClick={() => onDay(next === view.latest_day ? null : next)}>
        <ChevronIcon />
      </button>
    </div>
  );
}

function Kpi({ kpi }) {
  return (
    <div className="dash-card">
      <div className="muted small">{kpi.label}</div>
      <div className="dash-value">
        {amount(kpi.value, kpi.decimals)}
        {kpi.unit && <span className="dash-unit"> {kpi.unit}</span>}
      </div>
      <div className="small">
        <Change pct={kpi.change_pct} />{' '}
        <span className="muted">{kpi.usual == null ? 'nothing to compare with' : `usual ${amount(kpi.usual, kpi.decimals)}`}</span>
      </div>
    </div>
  );
}

/** A change says its direction with a sign and an arrow, never with the colour alone. */
function Change({ pct }) {
  if (pct == null) return null;
  const tone = changeTone(pct);
  return (
    <strong className={`dash-change is-${tone}`}>
      {tone !== 'flat' && <span aria-hidden="true">{tone === 'up' ? '▲ ' : '▼ '}</span>}
      {changeText(pct)}
    </strong>
  );
}

function Trend({ scope, title, name, unit }) {
  const data = useMemo(() => {
    const last = scope.trend.length - 1;
    return {
      labels: scope.trend.map((p) => shortDay(p.day)),
      tick: (i) => (last - i) % 7 === 0, // the same weekday as the day shown
      values: scope.trend.map((p) => p.value),
      name,
      unit,
    };
  }, [scope, name, unit]);
  return (
    <section className="dash-card">
      <h3>{title}</h3>
      <p className="muted small">{sentences([scope.label, unit && `${unit} per day`].filter(Boolean).join(', '))}</p>
      <DashboardChart data={data} label={`${title}, ${scope.label}`} />
    </section>
  );
}

function Hours({ part, where, name, usualName }) {
  const data = useMemo(
    () => ({
      labels: part.items.map((i) => (part.name === 'hour' ? `${i.item}:00` : i.item)),
      tick: (i) => i % 2 === 0,
      values: part.items.map((i) => i.value),
      usual: part.items.some((i) => i.usual != null) ? part.items.map((i) => i.usual) : null,
      name,
      usualName,
      unit: part.unit,
    }),
    [part, name, usualName],
  );
  return (
    <section className="dash-card">
      <h3>{part.title}</h3>
      <p className="muted small">{sentences([where, part.unit].filter(Boolean).join(', '), part.note)}</p>
      <DashboardChart data={data} label={`${part.title}, ${name} and a ${lower(usualName)}`} />
    </section>
  );
}

/** Horizontal bars with the usual day as a mark; every number is written, so no tooltip is needed. */
function BarList({ title, note, unit, items, usualName, picked = null }) {
  return (
    <section className="dash-card">
      <h3>{title}</h3>
      <p className="muted small">
        {sentences(unit, note, `The mark is a ${lower(usualName)}.`)}
      </p>
      <ul className="dash-bars">
        {bars(items).map((item) => (
          <li key={item.item} className={picked && picked !== item.item ? 'is-other' : ''}
            title={item.usual == null ? undefined : `${usualName}: ${amount(item.usual)} ${unit ?? ''}`}>
            <div className="dash-bar-text">
              <span>{item.item}</span>
              <span className="dash-bar-value">
                <b>{amount(item.value)}</b> <Change pct={item.change_pct} />
              </span>
            </div>
            <div className="dash-bar" aria-hidden="true">
              <i style={{ width: `${item.width}%` }} />
              {item.mark != null && <em style={{ left: `${item.mark}%` }} />}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function HowUpdated({ view }) {
  const [open, setOpen] = useState(false);
  const { checks, queries } = view.numbers;
  const updated = new Date(view.updated_at).toLocaleString('en-GB', {
    day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
  });
  return (
    <section className="dash-card">
      <div className="row-between wrap">
        <div>
          <h3>How this was updated</h3>
          <p className="muted small">
            {view.dataset_name}, {updated}. {queries.length} approved queries, read-only. No AI wrote these numbers.
          </p>
        </div>
        <button type="button" className="btn btn-small" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? 'Hide the SQL' : 'View the approved SQL'}
        </button>
      </div>
      <ul className="dash-checks">
        {checks.map((check) => {
          const fine = check.status === 'pass' || check.status === 'info';
          return (
            <li key={check.name}>
              <span className={fine ? 'tone-text-ok' : 'tone-text-wait'} role="img" aria-label={fine ? 'Fine' : 'Check'}>
                {fine ? <CheckIcon size={18} /> : <AlertIcon size={18} />}
              </span>
              <span>{check.detail}</span>
            </li>
          );
        })}
      </ul>
      {open && (
        <div className="stack-lg">
          {queries.map((query, i) => (
            <QueryBlock key={query.name} number={i + 1} purpose={query.purpose} sql={query.sql} />
          ))}
        </div>
      )}
    </section>
  );
}

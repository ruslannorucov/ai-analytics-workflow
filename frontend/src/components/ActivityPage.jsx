import { Fragment, useEffect, useState } from 'react';

import { activityFileUrl, listActivity, listUsers } from '../api/client';
import { activityQuery, AREAS, detailLines, NO_FILTERS, objectHash, summary } from '../state/activity';
import { roleName } from '../state/session';
import { formatMoment } from './format';
import Header from './Header';
import { Notice } from './Notice';
import QueryBlock from './QueryBlock';

const TYPING_PAUSE_MS = 300;

/**
 * The activity log (owners only): who did what, and when. Nothing here can be changed. The
 * filters work on the server, and "Export to Excel" gets the entries of the same filters.
 */
export default function ActivityPage({ theme, onTheme, onMenu }) {
  const [filters, setFilters] = useState(NO_FILTERS);
  const [users, setUsers] = useState([]);
  const [page, setPage] = useState(null); // { items, more }
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState(null);
  const query = activityQuery(filters);

  useEffect(() => {
    listUsers().then((found) => setUsers(found.items)).catch(() => {}); // the log says what is wrong
  }, []);

  useEffect(() => {
    let current = true;
    const timer = setTimeout(() => {
      listActivity(query)
        .then((found) => {
          if (!current) return;
          setPage(found);
          setError(null);
        })
        .catch((err) => current && setError(err.message));
    }, TYPING_PAUSE_MS);
    return () => {
      current = false; // the filters changed, or the page is closed
      clearTimeout(timer);
    };
  }, [query]);

  const loadMore = async () => {
    setLoadingMore(true);
    try {
      const older = await listActivity(activityQuery(filters, { before_id: page.items.at(-1).id }));
      setPage((shown) => (shown === page ? { ...older, items: [...page.items, ...older.items] } : shown));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingMore(false);
    }
  };

  const set = (name) => (event) => setFilters({ ...filters, [name]: event.target.value });
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return (
    <main className="main">
      <Header title="Activity log" theme={theme} onTheme={onTheme} onMenu={onMenu} />
      <div className="main-scroll">
        <div className="main-col activity-page">
          <p className="muted small">
            Who did what, and when. Entries are written by the platform; nobody can change or delete them here.
          </p>
          <div className="activity-filters">
            <label>From<input type="date" className="field" value={filters.from} max={filters.to} onChange={set('from')} /></label>
            <label>To<input type="date" className="field" value={filters.to} min={filters.from} onChange={set('to')} /></label>
            <label>
              Person
              <select className="field" value={filters.userId} onChange={set('userId')}>
                <option value="">Everybody</option>
                {users.map((user) => <option key={user.id} value={user.id}>{user.name} ({user.email})</option>)}
              </select>
            </label>
            <label>
              Action
              <select className="field" value={filters.area} onChange={set('area')}>
                <option value="">All</option>
                {AREAS.map(([name, label]) => <option key={name} value={name}>{label}</option>)}
              </select>
            </label>
            <label>
              Search
              <input type="search" className="field" maxLength={200} value={filters.text} onChange={set('text')}
                placeholder="Name, question, table…" />
            </label>
            <div className="activity-actions">
              {query && <button type="button" className="btn btn-small" onClick={() => setFilters(NO_FILTERS)}>Clear</button>}
              <a className="btn btn-small" href={activityFileUrl(activityQuery(filters, { time_zone: zone }))} download>
                Export to Excel
              </a>
            </div>
          </div>
          {error && <Notice tone="bad">{error}</Notice>}
          {!page && !error && <p className="muted">Loading…</p>}
          {page?.items.length === 0 && <p className="muted">Nothing happened with these filters.</p>}
          {page?.items.length > 0 && <Entries items={page.items} />}
          {page?.more && (
            <button type="button" className="btn activity-more" disabled={loadingMore} onClick={loadMore}>
              {loadingMore ? 'Loading…' : 'Load more'}
            </button>
          )}
        </div>
      </div>
    </main>
  );
}

function Entries({ items }) {
  const [openId, setOpenId] = useState(null);
  return (
    <div className="activity-table">
      <table>
        <thead>
          <tr><th>Time</th><th>Person</th><th>Action</th><th>Object</th><th>Details</th></tr>
        </thead>
        <tbody>
          {items.map((entry) => {
            const open = entry.id === openId;
            const hash = objectHash(entry);
            return (
              <Fragment key={entry.id}>
                <tr className={open ? 'is-open' : ''}>
                  <td className="activity-time">{formatMoment(entry.at)}</td>
                  <td>
                    {entry.user_name}
                    {entry.user_role && <span className="muted small"> · {roleName(entry.user_role)}</span>}
                    {entry.user_email && <div className="muted small">{entry.user_email}</div>}
                  </td>
                  <td>
                    {entry.label}
                    {entry.outcome !== 'done' && (
                      <span className="pill tone-bad activity-outcome">{entry.outcome === 'refused' ? 'Refused' : 'Failed'}</span>
                    )}
                  </td>
                  <td>{hash ? <a href={hash}>{entry.target_name ?? entry.target_type}</a> : entry.target_name}</td>
                  <td>
                    <button type="button" className="activity-detail" aria-expanded={open} onClick={() => setOpenId(open ? null : entry.id)}>
                      <span>{summary(entry) || entry.address || 'Show'}</span>
                    </button>
                  </td>
                </tr>
                {open && <tr className="activity-more-row"><td colSpan={5}><Details entry={entry} /></td></tr>}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Details({ entry }) {
  const lines = detailLines(entry);
  return (
    <div className="stack">
      {lines.length > 0 && (
        <dl className="activity-lines">
          {lines.map(([name, value]) => <Fragment key={name}><dt>{name}</dt><dd>{value}</dd></Fragment>)}
        </dl>
      )}
      {(entry.details.sql ?? []).map((query, index) => <QueryBlock key={index} number={index + 1} purpose={query.purpose} sql={query.sql} />)}
      {lines.length === 0 && !entry.details.sql && <p className="muted small">There is nothing more to say about it.</p>}
    </div>
  );
}

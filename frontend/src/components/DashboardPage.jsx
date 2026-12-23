import { useCallback, useEffect, useRef, useState } from 'react';

import { editDashboard, getDashboard, refreshDashboard, saveFilters, writeInsights } from '../api/client';
import { leftOutNote, sourceLine } from '../state/charts';
import { cardGroups, changeCard, draftCard, draftChanges, draftProblem, newDraft, periodText, summary } from '../state/dashboard';
import { nextClick } from '../state/filters';
import { analysesOf, isPlanShown } from '../state/plan';
import { useCanWork } from '../state/session';
import { useDashboardChat } from '../state/useDashboardChat';
import { useDashboardFilters } from '../state/useDashboardFilters';
import { useDashboardPlan } from '../state/useDashboardPlan';
import AddChartDialog from './AddChart';
import BriefForm from './BriefForm';
import { CardFilterButton, CardFilterNote } from './CardFilter';
import ChartEditor from './ChartEditor';
import ChartView from './ChartView';
import ChatLauncher from './ChatLauncher';
import ChatPanel from './ChatPanel';
import DataTable from './DataTable';
import FilterBar from './FilterBar';
import { formatDay, formatMetric, formatMoment, humanize, localTimes } from './format';
import Header from './Header';
import { AlertIcon, ChartIcon, EditIcon, PlusIcon, RefreshIcon, SparkIcon, TrashIcon } from './icons';
import { Notice } from './Notice';
import PeriodChoice from './PeriodChoice';
import PlanPanel from './PlanPanel';

/**
 * An open dashboard: its cards, "Add chart" and "Edit". The server says where each card goes:
 * key numbers on top, time series over the full width, other charts two in a row. A card is
 * a stored result, so the page opens without a query; it names its data source and leads to
 * the analysis behind it (onAnalysis(analysisId, runId)). onAnalysesChanged: a plan started an
 * analysis, or one of its analyses ended.
 *
 * A daily job refreshes the numbers and writes a short insight per card. When it has not run
 * yet, the page shows the stored numbers at once and asks for both itself (refresh_due,
 * insights_due); the button beside "Updated" does it at any time.
 *
 * Filters (FilterBar, the filter button of a card, a click on a bar or point) show other numbers of the same
 * cards: the server runs their queries with the filter in it. Only "Save for everyone" stores them.
 *
 * Edit works on a draft: the cards show it at once, Save stores all of it, Cancel nothing.
 * Moving cards is not a part of it. The analyses never change.
 *
 * A dashboard can be built from a written brief: PlanPanel above the cards shows what the Dashboard
 * Agent proposes and, after the yes, how far it is. The results land here one by one.
 *
 * A viewer (state/session.js) looks and filters: no Edit, no plan, no saved filters, and the chat to read.
 *
 * The chat behind the robot button answers from the cards and the analyses behind them. A new
 * analysis starts only after a yes, and then opens on its own page.
 */
const SUGGESTIONS = ['What stands out on this dashboard?', 'What changed the most, and when?', 'Which numbers need attention?'];
const WAIT_MS = 3000; // another page refreshes this dashboard: look again after this time ...
const WAITS = 10; // ... at most this often
const MARK_MS = 2500; // how long a card stays marked after "show it on the dashboard"

export default function DashboardPage({ id, title, theme, onTheme, onMenu, onAnalysis, onNewAnalysis, onChanged, onAnalysesChanged }) {
  const canWork = useCanWork();
  const [view, setView] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0); // counts reloads
  const [adding, setAdding] = useState(false); // the "Add chart" window is open
  const [draft, setDraft] = useState(null); // see state/dashboard.js; null: not editing
  const [open, setOpen] = useState(null); // the card whose form is open
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(null);
  const [chatOpen, setChatOpen] = useState(false);
  const [marked, setMarked] = useState(null); // the card a source of an answer points at
  const [updating, setUpdating] = useState(null); // 'numbers' | 'insights' while they are refreshed
  const [updateError, setUpdateError] = useState(null);
  const filters = useDashboardFilters(id, view);
  const [savingFilters, setSavingFilters] = useState(false);
  const chat = useDashboardChat(id, filters.request);
  const reload = useCallback(() => {
    setAttempt((n) => n + 1);
    onChanged();
  }, [onChanged]);
  const planning = useDashboardPlan(id, view, reload);
  const started = analysesOf(planning.plan); // analyses the plan has started, and how far they are
  useEffect(() => onAnalysesChanged(), [started, onAnalysesChanged]);
  const [describing, setDescribing] = useState(false); // "Describe what you need" of a dashboard with cards
  const here = useRef(true); // false: the user left this page
  const newest = useRef(0); // the newest update: an older one that is still on its way stops

  // New numbers first, then the insights about them. force: the button, also when nothing is due.
  const bringUpToDate = useCallback(
    async (loaded, force = false) => {
      const turn = ++newest.current;
      const active = () => here.current && turn === newest.current;
      let shown = loaded;
      setUpdateError(null);
      try {
        for (let tries = 0; (shown.refresh_due || (force && tries === 0)) && tries < WAITS; tries += 1) {
          setUpdating('numbers');
          if (tries > 0) await new Promise((done) => { setTimeout(done, WAIT_MS); });
          if (!active()) return;
          shown = await refreshDashboard(id, force);
          if (!active()) return;
          setView(shown);
        }
        if (shown.insights_due || force) {
          setUpdating('insights');
          const { dashboard, error: problem } = await writeInsights(id, force);
          if (!active()) return;
          setView(dashboard);
          if (problem) setUpdateError(`No new insights: ${problem}`);
        }
      } catch (err) {
        if (active()) setUpdateError(`The update did not work: ${err.message}`);
      } finally {
        if (active()) setUpdating(null);
      }
    },
    [id],
  );

  useEffect(() => {
    let current = true;
    setError(null);
    getDashboard(id)
      .then((loaded) => {
        if (!current) return;
        setView(loaded);
        bringUpToDate(loaded);
      })
      .catch((err) => current && setError(err));
    return () => {
      current = false;
    };
  }, [id, attempt, bringUpToDate]);

  const change = useCallback(
    async (changes) => {
      const saved = await editDashboard(id, changes);
      setView(saved);
      bringUpToDate(saved); // a card that is kept up to date from now on
      onChanged();
    },
    [id, onChanged, bringUpToDate],
  );
  const rename = useCallback((name) => change({ title: name }), [change]);

  const keepFilters = async () => {
    setSavingFilters(true);
    setUpdateError(null);
    try {
      const saved = await saveFilters(id, filters.active);
      if (!here.current) return;
      setView(saved);
      filters.change(null);
      bringUpToDate(saved); // the insights about the filtered numbers
      onChanged();
    } catch (err) {
      setUpdateError(`The filters were not saved: ${err.message}`);
    } finally {
      setSavingFilters(false);
    }
  };

  const edit = (next) => {
    setDraft(next);
    setOpen(null);
    setSaveError(null);
  };
  const save = async () => {
    const changes = draftChanges(view, draft);
    if (!changes) return edit(null);
    setSaving(true);
    setSaveError(null);
    try {
      await change(changes);
      return edit(null);
    } catch (err) {
      return setSaveError(err.message);
    } finally {
      setSaving(false);
    }
  };
  // What a card gets while the dashboard is edited.
  const editing = (card) => draft && {
    open: open === card.id,
    removed: draft.removed.includes(card.id),
    onOpen: () => setOpen(open === card.id ? null : card.id),
    onChange: (next) => setDraft(changeCard(draft, card.id, next)),
    onRemove: () => setDraft({ ...draft, removed: [...draft.removed, card.id] }),
    onKeep: () => setDraft({ ...draft, removed: draft.removed.filter((other) => other !== card.id) }),
  };

  // An analysis that has started opens at once, whether by the button or by a "yes" in the chat.
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false; // the user left this page: a late answer must not take them away again
    };
  }, []);
  const follow = async (answer) => {
    const message = await answer;
    if (message?.kind === 'new_analysis' && here.current) onAnalysis(message.details.analysis_id);
  };
  const showSource = (source) => {
    if (source.type !== 'card') return onAnalysis(source.analysis_id, source.run_id);
    if (window.matchMedia('(max-width: 900px)').matches) setChatOpen(false); // the chat covers the page there
    return setMarked({ id: source.card_id }); // a new object each time: the same card can be shown again
  };
  useEffect(() => {
    if (!marked) return undefined;
    document.getElementById(`card-${marked.id}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    const timer = setTimeout(() => setMarked(null), MARK_MS);
    return () => clearTimeout(timer);
  }, [marked]);

  const gone = error?.status === 404 || error?.status === 422; // 422: a link to a dashboard of an older version
  // Edit is about what everybody sees: the filters of the moment wait until it is closed.
  const { numbers, charts } = cardGroups(((draft ? view : filters.shown)?.cards ?? []).map((card) => draftCard(card, draft)));
  const filtering = draft ? null : filters;
  const problem = draft && draftProblem(view, draft);
  const canAsk = view?.cards.length > 0;
  return (
    <>
      <main className="main">
        <Header title={view?.title ?? title ?? 'Dashboard'} section="Dashboards" theme={theme} onTheme={onTheme}
          onMenu={onMenu} onRename={view && !draft ? rename : null} />
        <div className="main-scroll">
          <div className="dash">
            {gone && <Notice tone="bad">This dashboard does not exist or was deleted.</Notice>}
            {error && !gone && (
              <Notice tone="bad">
                {error.message}{' '}
                <button type="button" className="link-btn" onClick={() => setAttempt((n) => n + 1)}>Try again</button>
              </Notice>
            )}
            {!view && !error && <p className="muted" role="status">Loading the dashboard…</p>}
            {canWork && isPlanShown(planning.plan) && !draft && <PlanPanel plan={planning} onAnalysis={onAnalysis} />}
            {describing && !isPlanShown(planning.plan) && !draft && (
              <section className="plan" aria-label="Build from a brief">
                <BriefForm label="What do you want to add?" busy={planning.busy === 'plan'} error={planning.error}
                  onSubmit={async (brief) => {
                    if (await planning.propose(brief)) setDescribing(false);
                  }}>
                  <button type="button" className="btn" disabled={Boolean(planning.busy)} onClick={() => setDescribing(false)}>Cancel</button>
                </BriefForm>
              </section>
            )}
            {canWork && view?.cards.length === 0 && !draft && !isPlanShown(planning.plan) && (
              <Empty planning={planning} onAdd={() => setAdding(true)} />
            )}
            {!canWork && view?.cards.length === 0 && <p className="muted">This dashboard is empty.</p>}
            {view?.cards.length > 0 && !draft && (
              <div className="dash-bar">
                <span className="dash-state muted small">
                  <span>{summary(view.cards)}</span>
                  <span role="status">
                    {updating === 'numbers' && 'Updating the numbers…'}
                    {updating === 'insights' && 'Writing the insights…'}
                    {!updating && view.refreshed_at && `Updated ${formatMoment(view.refreshed_at)}`}
                  </span>
                  {canWork && (
                    <button type="button" className="icon-btn icon-btn-small" title="Update now" aria-label="Update now"
                      disabled={Boolean(updating)} onClick={() => bringUpToDate(view, true)}>
                      <RefreshIcon size={15} className={updating ? 'is-turning' : undefined} />
                    </button>
                  )}
                </span>
                {canWork && (
                  <span className="actions">
                    <button type="button" className="btn btn-small" onClick={() => setAdding(true)}>
                      <PlusIcon size={15} /> Add chart
                    </button>
                    <button type="button" className="btn btn-small" disabled={Boolean(updating)} onClick={() => edit(newDraft(view))}>
                      <EditIcon size={15} /> Edit
                    </button>
                  </span>
                )}
                {updateError && <p className="error-text small" role="alert">{localTimes(updateError)}</p>}
              </div>
            )}
            {view?.cards.length > 0 && !draft && (
              <FilterBar filters={filters} view={view} saving={savingFilters} onSave={canWork ? keepFilters : null} />
            )}
            {draft && (
              <form className="dash-bar is-editing" aria-label="Edit the dashboard" onSubmit={(event) => {
                event.preventDefault();
                save();
              }}>
                <label className="dash-name">
                  <span className="label">Dashboard name</span>
                  <input className="field" value={draft.title} maxLength={120}
                    onChange={(event) => setDraft({ ...draft, title: event.target.value })} />
                </label>
                <span className="actions">
                  <button type="submit" className="btn btn-small btn-primary" disabled={saving || Boolean(problem)}>
                    {saving ? 'Saving…' : 'Save'}
                  </button>
                  <button type="button" className="btn btn-small" disabled={saving} onClick={() => edit(null)}>Cancel</button>
                </span>
                {(problem || saveError) && <p className="error-text small" role="alert">{problem ?? saveError}</p>}
              </form>
            )}
            {numbers.length > 0 && (
              <section className={`dash-numbers ${filtering?.busy ? 'is-busy' : ''}`} aria-label="Key numbers">
                {numbers.map((card) => <NumberCard key={card.id} card={card} filters={filtering} marked={marked?.id === card.id} edit={editing(card)} onAnalysis={onAnalysis} />)}
              </section>
            )}
            {charts.length > 0 && (
              <section className={`dash-charts ${filtering?.busy ? 'is-busy' : ''}`} aria-label="Charts">
                {charts.map((card) => <ChartCard key={card.id} card={card} filters={filtering} marked={marked?.id === card.id} edit={editing(card)} onAnalysis={onAnalysis} />)}
              </section>
            )}
          </div>
        </div>
        {adding && view && (
          <AddChartDialog
            dashboard={view}
            onNewAnalysis={() => onNewAnalysis(view)}
            onDescribe={view.cards.length === 0 || isPlanShown(planning.plan) ? null : () => {
              setAdding(false);
              setDescribing(true);
            }}
            onChanged={reload}
            onClose={() => setAdding(false)}
          />
        )}
        {canAsk && !chatOpen && !draft && (
          <ChatLauncher wiggle={0} title="Ask about this dashboard" onOpen={() => setChatOpen(true)} />
        )}
      </main>
      {canAsk && chatOpen && (
        <ChatPanel
          chat={chat}
          title="Ask about this dashboard"
          subtitle="From its charts and their analyses"
          placeholder="Ask about this dashboard…"
          basis="on the dashboard or in its analyses"
          invitation="Ask about the charts and numbers on this page. When a question needs a new analysis, I ask you before I start it."
          suggestions={SUGGESTIONS}
          onSend={(text, editOf = null) => follow(chat.send(text, { editOf }))}
          onAccept={(offer) => follow(chat.accept(offer))}
          onRetry={(message) => follow(chat.retry(message))}
          onResend={() => follow(chat.resend())}
          onOpenAnalysis={onAnalysis}
          onShowSource={showSource}
          onClose={() => setChatOpen(false)}
        />
      )}
    </>
  );
}

function Empty({ planning, onAdd }) {
  return (
    <section className="dash-empty">
      <div className="welcome-icon" aria-hidden="true"><ChartIcon size={26} /></div>
      <h2>This dashboard is empty</h2>
      <p className="muted">
        Say what it should show, or add charts and key numbers one by one from the analyses you already have.
      </p>
      <BriefForm busy={planning.busy === 'plan'} error={planning.error} onSubmit={planning.propose}>
        <button type="button" className="btn" disabled={Boolean(planning.busy)} onClick={onAdd}>
          <PlusIcon size={16} /> Add chart
        </button>
      </BriefForm>
    </section>
  );
}

function NumberCard({ card, filters, marked, edit, onAnalysis }) {
  const { metric } = card;
  const name = metric.description ?? humanize(metric.name);
  if (edit?.removed) return <RemovedCard name={name} onKeep={edit.onKeep} />;
  return (
    <article id={`card-${card.id}`} className={`dash-card ${edit?.open ? 'is-open' : ''} ${marked ? 'is-marked' : ''}`}>
      <div className="dash-card-head">
        <div className="muted small">{name}</div>
        {edit && <CardTools name={name} edit={edit} />}
        {filters && <CardFilterButton card={card} name={name} filters={filters} />}
      </div>
      {card.empty ? <p className="muted dash-no-data">No data for these filters.</p> : (
        <div className="dash-value">
          {formatMetric(metric)}
          {metric.unit && metric.unit !== '%' && <span className="dash-unit"> {metric.unit}</span>}
        </div>
      )}
      {filters && <CardFilterNote card={card} options={filters.options} />}
      <Insight text={card.insight} />
      {edit?.open && (
        <div className="chart-editor">
          <div className="editor-grid">
            <label>
              <span className="label">Title</span>
              <input value={name} maxLength={120} onChange={(event) => edit.onChange({ title: event.target.value })} />
            </label>
            <Brief card={card} onChange={edit.onChange} />
          </div>
          <PeriodChoice period={card.period} name={`period-${card.id}`} onChange={(period) => edit.onChange({ period })} />
        </div>
      )}
      <Origin card={card} onAnalysis={edit ? null : onAnalysis} />
    </article>
  );
}

function ChartCard({ card, filters, marked, edit, onAnalysis }) {
  const [showData, setShowData] = useState(false);
  const { chart, query } = card;
  const leftOut = leftOutNote(chart, query);
  if (edit?.removed) return <RemovedCard name={chart.title} size={card.size} onKeep={edit.onKeep} />;
  return (
    <article id={`card-${card.id}`}
      className={`dash-card dash-chart is-${card.size} ${edit?.open ? 'is-open' : ''} ${marked ? 'is-marked' : ''}`}>
      <div className="dash-card-head">
        <div>
          <h3>{chart.title}</h3>
          {chart.caption && <p className="muted small">{chart.caption}</p>}
          {leftOut && <p className="muted small">{leftOut}</p>}
          {filters && <CardFilterNote card={card} options={filters.options} />}
          <Insight text={card.insight} />
        </div>
        {edit && <CardTools name={chart.title} edit={edit} />}
        {filters && <CardFilterButton card={card} name={chart.title} filters={filters} />}
      </div>
      {card.empty ? <p className="muted dash-no-data">No data for these filters.</p> : (
        <ChartView chart={chart} query={query} label={`${chart.title}. ${sourceLine(chart, query)}`}
          picked={filters?.click?.card_id === card.id ? filters.click.value : null}
          onPick={filters?.options?.clicks[card.id] ? (value) => filters.setClick((now) => nextClick(now, card.id, value)) : null} />
      )}
      {edit?.open && (
        <ChartEditor chart={chart} queries={[query]} onChange={(next) => edit.onChange({ chart: next })}>
          <div className="editor-grid">
            <Brief card={card} onChange={edit.onChange} />
          </div>
          <PeriodChoice period={card.period} name={`period-${card.id}`} onChange={(period) => edit.onChange({ period })} />
        </ChartEditor>
      )}
      <Origin card={card} onAnalysis={edit ? null : onAnalysis}>
        <button type="button" className="link-btn small" onClick={() => setShowData((v) => !v)} aria-expanded={showData}>
          {showData ? 'Hide data' : 'Show data'}
        </button>
      </Origin>
      {showData && <DataTable chart={chart} query={query} />}
    </article>
  );
}

/** The two buttons of a card while the dashboard is edited. */
function CardTools({ name, edit }) {
  return (
    <div className="figure-tools">
      <button type="button" className="icon-btn icon-btn-small" title="Edit this card" aria-label={`Edit "${name}"`}
        aria-expanded={edit.open} onClick={edit.onOpen}>
        <EditIcon size={16} />
      </button>
      <button type="button" className="icon-btn icon-btn-small" title="Remove from the dashboard"
        aria-label={`Remove "${name}" from the dashboard`} onClick={edit.onRemove}>
        <TrashIcon size={16} />
      </button>
    </div>
  );
}

/** The short text about the newest numbers of a card. */
function Insight({ text }) {
  if (!text) return null;
  return (
    <p className="dash-insight small">
      <SparkIcon size={15} />
      <span>{text}</span>
    </p>
  );
}

/** What the insight of a card should look at. */
function Brief({ card, onChange }) {
  return (
    <label>
      <span className="label">Brief for its insight</span>
      <input value={card.brief} maxLength={300} placeholder="e.g. Compare the weekends"
        onChange={(event) => onChange({ brief: event.target.value })} />
      <span className="muted small">Its next daily insight looks at this.</span>
    </label>
  );
}

/** In the place of a card that Save will take off. */
function RemovedCard({ name, size = 'number', onKeep }) {
  return (
    <article className={`dash-card dash-chart is-removed is-${size}`}>
      <p className="muted small">“{name}” is removed when you save. Its analysis stays.</p>
      <div>
        <button type="button" className="btn btn-small" onClick={onKeep}>Keep it</button>
      </div>
    </article>
  );
}

/** Where a card comes from: its data source, the days it covers, its analysis (onAnalysis null: no link). */
function Origin({ card, onAnalysis, children }) {
  const { period } = card;
  const kept = period.mode === 'rolling' ? 'Kept up to date' : 'Stays as it is';
  return (
    <div className="dash-origin small">
      <span className="muted" title={`${kept}. Calculated ${formatMoment(card.data_at)}.`}>
        {card.dataset_name} · {periodText(period) || formatDay(card.data_at)}
      </span>
      {card.refresh_error && (
        <span className="dash-stale" title={card.refresh_error}>
          <AlertIcon size={14} /> Not updated: {card.refresh_error}
        </span>
      )}
      <span className="dash-links">
        {children}
        {card.analysis_title === null && <span className="muted">Analysis deleted</span>}
        {card.analysis_title !== null && onAnalysis && (
          <button type="button" className="link-btn small" title={card.analysis_title}
            onClick={() => onAnalysis(card.analysis_id, card.run_id)}>
            Open analysis
          </button>
        )}
      </span>
    </div>
  );
}

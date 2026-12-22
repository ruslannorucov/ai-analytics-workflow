import { reportFileUrl } from '../api/client';
import {
  activeNodeId, analysisPlan, analysisResult, capabilityGaps, findingCheck, insightReport, isFinished, keyMetrics,
  qualityReport,
} from '../state/runState';
import { numberCard } from '../state/dashboard';
import { formatDuration, formatMetric, formatNumber, humanize } from './format';
import { AlertIcon, CheckIcon, FlaskIcon, QualityIcon } from './icons';
import { AddToDashboardButton } from './AddToDashboard';
import CopyButton from './CopyButton';
import ExportMenu from './ExportMenu';
import ReportCharts from './ReportCharts';


/** The Data Quality Agent's checks: problems first, then how many passed. */
export function DataQuality({ report }) {
  const problems = report.checks
    .filter((c) => c.status !== 'pass')
    .sort((a, b) => ['fail', 'warning', 'info'].indexOf(a.status) - ['fail', 'warning', 'info'].indexOf(b.status));
  const passed = report.checks.length - problems.length;
  return (
    <div className="stack" aria-label="Data quality checks">
      <p className="row-gap small">
        <QualityIcon size={15} /> Data quality checks
      </p>
      <p className="muted small">
        {passed} of {report.checks.length} checks passed
        {problems.length === 0 ? '. Nothing found that affects this answer.' : '.'}
      </p>
      {problems.map((check) => (
        <div className={`quality-item q-${check.status}`} key={`${check.scope}-${check.name}`}>
          <p>
            <span className="quality-status">{check.status === 'info' ? 'note' : check.status}</span> {check.detail}
          </p>
          {check.recommendation && <p className="small muted">{check.recommendation}</p>}
        </div>
      ))}
    </div>
  );
}

/** What our code found when it checked the numbers of a finding against the analysis. */
function numbersNote(check) {
  if (check.found_elsewhere?.length > 0) return ' · Numbers found in the analysis';
  return check.checked.length > 0 ? ' · Numbers match the evidence' : '';
}

/** Evidence names -> the metrics' plain descriptions, as in the PDF ("Highest monthly late rate"). */
export function evidenceText(names, metrics) {
  const byName = new Map((metrics ?? []).map((m) => [m.name.toLowerCase(), m]));
  return names
    .map((name) => {
      const metric = byName.get(name.trim().toLowerCase());
      return metric ? metric.description || humanize(metric.name) : name;
    })
    .join('; ');
}

/** The report as plain text, to paste into a message: the answer and the verified findings. */
const reportText = (report) =>
  [report.headline, report.answer, report.verified_findings.map((f) => `- ${f.statement}`).join('\n')]
    .filter(Boolean)
    .join('\n\n');

/**
 * The Insight Agent's report in the same order as the PDF: the answer first (title, question,
 * key numbers, summary, figures, findings, recommendations, possible causes), then how it was
 * made (approach, calculations, data quality and limitations, the SQL, run details).
 */
export default function Report({ state, dataset, chartRevision = 0, children }) {
  const report = insightReport(state);

  if (!report) {
    const active = activeNodeId(state);
    return (
      <div className="empty">
        <div className="h3">{isFinished(state) ? 'This run has no report' : 'The report appears when the analysis finishes'}</div>
        <p className="muted">
          {isFinished(state)
            ? state.result?.error || 'The run ended before the Insight Agent.'
            : (active && state.nodes[active].activity) || 'Waiting for the agents.'}
        </p>
      </div>
    );
  }

  const metrics = keyMetrics(state);
  const analysis = analysisResult(state);
  const plan = analysisPlan(state);
  const rows = analysis?.queries.reduce((sum, q) => sum + q.row_count, 0);
  const quality = qualityReport(state);
  const gaps = capabilityGaps(state);
  const notes = [...report.limitations, ...(analysis?.notes ?? [])];
  const started = state.startedAt ? new Date(state.startedAt) : null;
  const meta = [
    dataset?.name,
    started && started.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }),
    state.status !== 'completed' && `Status: ${state.status.replace('_', ' ')}`,
  ].filter(Boolean);
  const details = [
    ['AI model', state.model],
    ['Duration', state.result?.duration_ms != null && formatDuration(state.result.duration_ms)],
    ['Result rows', rows != null && formatNumber(rows)],
    ['Run', state.runId],
  ].filter(([, value]) => value);

  return (
    <article className="report">
      <header className="report-head">
        <div>
          <div className="eyebrow">Analytics report</div>
          <h2 className="report-title">{report.headline}</h2>
          {state.question && <p className="report-subtitle">{state.question}</p>}
          <p className="muted small">{meta.join(' · ')}</p>
        </div>
        <div className="report-tools">
          <CopyButton text={reportText(report)} what="the answer and the key findings">
            Copy
          </CopyButton>
          <ExportMenu url={(format) => reportFileUrl(state.runId, format)} />
        </div>
      </header>

      {state.status === 'needs_review' && (
        <div className="notice tone-wait" role="status">
          Check this result before you use it. {state.nodes.insight?.error}
        </div>
      )}

      {metrics.length > 0 && (
        <section aria-label="Key numbers" className="tiles">
          {metrics.map((metric) => (
            <div className="tile-num" key={metric.name}>
              <div className="row-between">
                <div className="tile-value">{formatMetric(metric)}</div>
                <AddToDashboardButton small card={numberCard(state.runId, metric)}
                  label={metric.description || humanize(metric.name)} />
              </div>
              <div className="tile-caption">{metric.description || humanize(metric.name)}</div>
            </div>
          ))}
        </section>
      )}

      <section>
        <h3 className="label">Summary</h3>
        {report.answer.split(/\n\s*\n/).map((paragraph) => (
          <p key={paragraph.slice(0, 40)}>{paragraph}</p>
        ))}
      </section>

      {analysis && <ReportCharts runId={state.runId} analysis={analysis} revision={chartRevision} />}

      <section className="stack">
        <h3 className="label tone-text-ok">
          <CheckIcon size={15} /> Key findings
        </h3>
        {report.verified_findings.length === 0 && <p className="muted">No finding could be verified with the data.</p>}
        {report.verified_findings.map((finding, index) => {
          const check = findingCheck(state, index);
          return (
            <div className="finding" key={finding.statement}>
              <p>{finding.statement}</p>
              <p className="evidence">
                Calculated from: {evidenceText(finding.evidence, analysis?.metrics)}
                {check?.unmatched.length === 0 && numbersNote(check)}
              </p>
              {check?.unmatched.length > 0 && (
                <p className="evidence tone-text-wait">Not found in the analysis results: {check.unmatched.join(', ')}</p>
              )}
            </div>
          );
        })}
      </section>

      {report.recommendations.length > 0 && (
        <section>
          <h3 className="label">Recommendations</h3>
          <ul className="value-list">
            {report.recommendations.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </section>
      )}

      {gaps.length > 0 && (
        <section className="stack" aria-label="Not possible yet">
          <h3 className="label">
            <AlertIcon size={15} /> Not possible yet
          </h3>
          <ul className="value-list">
            {gaps.map((gap) => (
              <li key={gap.request}>
                {gap.request}. <span className="muted">{gap.reason}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {report.hypotheses.length > 0 && (
        <section className="stack">
          <h3 className="label tone-text-hyp">
            <FlaskIcon size={15} /> Possible causes to check
          </h3>
          <p className="muted small">Explanations that fit the results but that the data does not prove.</p>
          {report.hypotheses.map((h) => (
            <div className="hypothesis" key={h.statement}>
              <p>
                {h.statement} <span className="confidence">{h.confidence} confidence</span>
              </p>
              <p className="small">
                <span className="muted">Why: </span>
                {h.rationale}
              </p>
              <p className="small">
                <span className="muted">How to check: </span>
                {h.how_to_verify}
              </p>
            </div>
          ))}
        </section>
      )}

      <section className="appendix stack" aria-label="How this report was made">
        <h3 className="label">How this report was made</h3>
        {plan && (
          <details className="disclosure">
            <summary>Approach</summary>
            <div className="stack">
              {plan.objective && <p>{plan.objective}</p>}
              <ol className="plan-steps">
                {plan.steps.map((step) => (
                  <li key={step.step_id}>{step.task}</li>
                ))}
              </ol>
              {plan.assumptions?.length > 0 && (
                <>
                  <p className="small muted">Assumptions</p>
                  <ul className="value-list small">
                    {plan.assumptions.map((a) => (
                      <li key={a}>{a}</li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          </details>
        )}
        {analysis?.metrics.length > 0 && (
          <details className="disclosure">
            <summary>Calculations</summary>
            <p className="muted small">Every metric was computed by code from the query results, not by the AI model.</p>
            <table className="kv-table">
              <tbody>
                {analysis.metrics.map((m) => (
                  <tr key={m.name}>
                    <td>
                      {m.description || humanize(m.name)}
                      <div className="muted small mono">{m.name}</div>
                    </td>
                    <td className="num">
                      {formatMetric(m)}
                      {m.unit && m.unit !== '%' ? ` ${m.unit}` : ''}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        )}
        {(quality || notes.length > 0) && (
          <details className="disclosure">
            <summary>Data quality and limitations</summary>
            <div className="stack">
              {quality && <DataQuality report={quality} />}
              {notes.length > 0 && (
                <ul className="value-list">
                  {notes.map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                </ul>
              )}
            </div>
          </details>
        )}
        {children}
        <details className="disclosure">
          <summary>Run details</summary>
          <table className="kv-table">
            <tbody>
              {details.map(([label, value]) => (
                <tr key={label}>
                  <td className="muted">{label}</td>
                  <td className="mono small">{value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      </section>
    </article>
  );
}

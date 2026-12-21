import { reportPdfUrl } from '../api/client';
import {
  activeNodeId, analysisResult, capabilityGaps, findingCheck, insightReport, isFinished, keyMetrics, qualityReport,
} from '../state/runState';
import { formatDuration, formatMetric, formatNumber, humanize } from './format';
import { AlertIcon, CheckIcon, DownloadIcon, FlaskIcon, QualityIcon } from './icons';


/** The Data Quality Agent's checks: problems first, then how many passed. */
function DataQuality({ report }) {
  const problems = report.checks
    .filter((c) => c.status !== 'pass')
    .sort((a, b) => ['fail', 'warning', 'info'].indexOf(a.status) - ['fail', 'warning', 'info'].indexOf(b.status));
  const passed = report.checks.length - problems.length;
  return (
    <section className="stack" aria-label="Data quality">
      <h3 className="label">
        <QualityIcon size={15} /> Data quality
      </h3>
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
    </section>
  );
}

/** What our code found when it checked the numbers of a finding against the analysis. */
function numbersNote(check) {
  if (check.found_elsewhere?.length > 0) return ' · Numbers found in the analysis';
  return check.checked.length > 0 ? ' · Numbers match the evidence' : '';
}

/** The Insight Agent's full report, with the numbers behind it (the result of an analysis). */
export default function Report({ state, dataset }) {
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
  const rows = analysis?.queries.reduce((sum, q) => sum + q.row_count, 0);
  const quality = qualityReport(state);
  const gaps = capabilityGaps(state);
  const meta = [
    dataset?.name,
    rows != null && `${formatNumber(rows)} result rows`,
    state.result?.duration_ms != null && formatDuration(state.result.duration_ms),
    state.model,
  ].filter(Boolean);

  return (
    <article className="report">
      <header className="report-head">
        <div>
          <h2 className="report-title">{report.headline}</h2>
          <p className="muted small">{meta.join(' · ')}</p>
        </div>
        <a className="btn btn-small" href={reportPdfUrl(state.runId)} download title="Download this report as a PDF file">
          <DownloadIcon size={15} />
          PDF
        </a>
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
              <div className="tile-value">{formatMetric(metric)}</div>
              <div className="tile-caption">{metric.description || humanize(metric.name)}</div>
            </div>
          ))}
        </section>
      )}

      <section>
        <h3 className="label">Answer</h3>
        {report.answer.split(/\n\s*\n/).map((paragraph) => (
          <p key={paragraph.slice(0, 40)}>{paragraph}</p>
        ))}
      </section>

      <section className="stack">
        <h3 className="label tone-text-ok">
          <CheckIcon size={15} /> Verified findings
        </h3>
        {report.verified_findings.length === 0 && <p className="muted">No finding could be verified with the data.</p>}
        {report.verified_findings.map((finding, index) => {
          const check = findingCheck(state, index);
          return (
            <div className="finding" key={finding.statement}>
              <p>{finding.statement}</p>
              <p className="evidence">
                Based on: {finding.evidence.join(', ')}
                {check?.unmatched.length === 0 && numbersNote(check)}
              </p>
              {check?.unmatched.length > 0 && (
                <p className="evidence tone-text-wait">Not found in the analysis results: {check.unmatched.join(', ')}</p>
              )}
            </div>
          );
        })}
      </section>

      {report.hypotheses.length > 0 && (
        <section className="stack">
          <h3 className="label tone-text-hyp">
            <FlaskIcon size={15} /> Hypotheses to check
          </h3>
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

      {report.limitations.length > 0 && (
        <section>
          <h3 className="label">Limitations</h3>
          <ul className="value-list muted">
            {report.limitations.map((l) => (
              <li key={l}>{l}</li>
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

      {quality && <DataQuality report={quality} />}

      <p className="soon-box">Charts come in a later version.</p>
    </article>
  );
}

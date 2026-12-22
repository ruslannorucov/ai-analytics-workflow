import { finalReportFileUrl } from '../api/client';
import { runLabel } from '../state/chat';
import ExportMenu from './ExportMenu';
import { evidenceText, DataQuality } from './Report';
import ReportCharts from './ReportCharts';
import { AlertIcon, CheckIcon } from './icons';

const paragraphs = (text) => text.split(/\n\s*\n/).filter((p) => p.trim());
const day = (iso) => new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });

/** Numbers of the Report Agent's text that our code found nowhere in the results. */
function unmatched(content) {
  const check = content.number_check ?? {};
  const all = [check.headline, check.summary, ...(check.takeaways ?? [])].flatMap((c) => c?.unmatched ?? []);
  return [...new Set(all)];
}

/**
 * The final report of an analysis, laid out like one report (answer first): the Report
 * Agent's overall answer, takeaways and recommendations; then each result's own report
 * as it is now (its charts are the same live, editable charts as in its tab); then one
 * appendix with how each result was made. Export: the newest version as PDF, PowerPoint or Excel.
 */
export default function FinalReport({
  final, analysis, dataset, messages, chartRevisions, editable, onOpenRun, onCombine,
}) {
  const { content } = final;
  const runs = analysis?.runs ?? [];
  const label = (runId) => {
    const run = runs.find((r) => r.id === runId);
    return run ? runLabel(run, messages) : 'Removed result';
  };
  const bySeq = new Map(final.sections.map((s) => [s.seq, s]));
  const doubtful = unmatched(content);
  const meta = [dataset?.name, `${final.sections.length} results`, day(final.created_at), `Version ${final.version}`];

  return (
    <article className="report final-report" aria-label="Final report">
      <header className="report-head">
        <div>
          <div className="eyebrow">Final report</div>
          <h2 className="report-title">{content.headline}</h2>
          <p className="report-subtitle">{analysis?.brief}</p>
          <p className="muted small">{meta.filter(Boolean).join(' · ')}</p>
        </div>
        <ExportMenu url={(format) => finalReportFileUrl(final.analysisId, format)} what="the final report" />
      </header>

      {final.new_results.length > 0 && (
        <div className="notice tone-wait row-gap" role="status">
          <span>
            {final.new_results.length === 1 ? 'One result is' : `${final.new_results.length} results are`} newer than
            this version.
          </span>
          {onCombine && (
            <button type="button" className="btn btn-small" onClick={onCombine}>
              Update the final report
            </button>
          )}
        </div>
      )}

      <section>
        <h3 className="label">Summary</h3>
        {paragraphs(content.summary).map((p) => (
          <p key={p.slice(0, 40)}>{p}</p>
        ))}
        {doubtful.length > 0 && (
          <p className="evidence tone-text-wait">Not found in the results, check before using: {doubtful.join(', ')}</p>
        )}
      </section>

      <section className="stack">
        <h3 className="label tone-text-ok">
          <CheckIcon size={15} /> Key takeaways
        </h3>
        {content.takeaways.map((takeaway) => (
          <div className="finding" key={takeaway.statement}>
            <p>{takeaway.statement}</p>
            <p className="evidence row-gap">
              From:
              {takeaway.calculations
                .filter((seq) => bySeq.has(seq))
                .map((seq) => (
                  <a key={seq} className="link-btn" href={`#result-${seq}`}>
                    {seq} · {label(bySeq.get(seq).run_id)}
                  </a>
                ))}
            </p>
          </div>
        ))}
      </section>

      {content.recommendations.length > 0 && (
        <section>
          <h3 className="label">Recommendations</h3>
          <ul className="value-list">
            {content.recommendations.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </section>
      )}

      {final.sections.map((section) => (
        <section className="final-section stack" id={`result-${section.seq}`} key={section.run_id}
          aria-label={`Result ${section.seq}`}>
          <div className="final-section-head">
            <div>
              <div className="eyebrow">Result {section.seq}</div>
              <h3 className="h3">{label(section.run_id)}</h3>
              <p className="muted small">{section.question}</p>
            </div>
            <button type="button" className="btn btn-small" onClick={() => onOpenRun(section.run_id)}>
              Open this result
            </button>
          </div>
          {section.status === 'needs_review' && (
            <p className="evidence tone-text-wait">
              <AlertIcon size={14} /> Check this result before you use it.
            </p>
          )}
          <p className="final-section-headline">{section.report.headline}</p>
          {paragraphs(section.report.answer).map((p) => (
            <p key={p.slice(0, 40)}>{p}</p>
          ))}
          {section.analysis && (
            <ReportCharts
              runId={section.run_id}
              analysis={section.analysis}
              editable={editable}
              revision={chartRevisions(section.run_id)}
            />
          )}
          {section.report.verified_findings.length > 0 && (
            <ul className="value-list">
              {section.report.verified_findings.map((finding) => (
                <li key={finding.statement}>
                  {finding.statement}
                  <div className="evidence">Calculated from: {evidenceText(finding.evidence, section.analysis?.metrics)}</div>
                </li>
              ))}
            </ul>
          )}
        </section>
      ))}

      {content.next_questions?.length > 0 && (
        <section>
          <h3 className="label">Questions to ask next</h3>
          <ul className="value-list">
            {content.next_questions.map((q) => (
              <li key={q}>{q}</li>
            ))}
          </ul>
        </section>
      )}

      <section className="appendix stack" aria-label="How this report was made">
        <h3 className="label">How this report was made</h3>
        <p className="muted small">
          The summary, takeaways and recommendations were written by the Report Agent from the results below; our
          code checked their numbers against the results. Each result was calculated by its own run of the agents.
        </p>
        {final.sections.map((section) => (
          <details className="disclosure" key={section.run_id}>
            <summary>
              Result {section.seq}: {label(section.run_id)}
            </summary>
            <div className="stack">
              {section.plan?.steps?.length > 0 && (
                <>
                  <p className="small muted">Approach</p>
                  <ol className="plan-steps">
                    {section.plan.steps.map((step) => (
                      <li key={step.step_id}>{step.task}</li>
                    ))}
                  </ol>
                </>
              )}
              {section.quality && <DataQuality report={section.quality} />}
              {section.report.limitations?.length > 0 && (
                <ul className="value-list small">
                  {section.report.limitations.map((l) => (
                    <li key={l}>{l}</li>
                  ))}
                </ul>
              )}
              {section.analysis?.queries.map((query) => (
                <div key={query.purpose}>
                  <p className="small muted">{query.purpose}</p>
                  <pre className="code">{query.sql}</pre>
                </div>
              ))}
            </div>
          </details>
        ))}
        <table className="kv-table">
          <tbody>
            <tr>
              <td className="muted">Report Agent model</td>
              <td className="mono small">{final.model}</td>
            </tr>
            <tr>
              <td className="muted">Combined</td>
              <td className="mono small">
                {day(final.created_at)} · {final.source === 'chat' ? 'asked in the chat' : 'Combine results button'}
              </td>
            </tr>
          </tbody>
        </table>
      </section>
    </article>
  );
}

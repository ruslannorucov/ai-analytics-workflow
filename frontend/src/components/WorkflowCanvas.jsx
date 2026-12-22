import { Background, Handle, MarkerType, Position, ReactFlow, useReactFlow } from '@xyflow/react';
import { useEffect, useMemo, useRef, useState } from 'react';

import {
  activeNodeId,
  edgeStatus,
  insightReport,
  isFinished,
  isUnanswerable,
  nodeStatus,
  reviewEdgeStatus,
  reviewStatus,
} from '../state/runState';
import { orderedNodes } from '../state/workflow';
import { clock, formatCost, formatDuration, formatNumber, localTimes, shortName } from './format';
import { CloseIcon, nodeIcon } from './icons';
import { RunAgainButton, RunStatusButton } from './RunButtons';
import StatusPill from './StatusPill';
import ValueView from './ValueView';

// Layout: agents from left to right with a human checkpoint below its agent; in a
// narrow box (a phone) agents from top to bottom with the checkpoint to the right.
const COLUMN_WIDTH = 330;
const CHECKPOINT_Y = 175;
const ROW_HEIGHT = 215;
const CHECKPOINT_X = 240;
const NARROW_BOX = 640; // px: below this the graph is drawn top to bottom
// Every node has this fixed size (.flow-node in styles.css). Giving it to React Flow
// up front means a node never waits for a measurement to become visible.
const NODE_SIZE = { width: 150, height: 136 };

/**
 * The workflow card in the middle of the analysis screen: a React Flow graph of the
 * agents, one line on what happens now, and details of a node you click.
 *
 * Structure (nodes, edges, labels) comes from GET /workflow. Every state (colour,
 * ring, badge, moving edge) comes from runState, i.e. from recorded events.
 */
export default function WorkflowCanvas({ state, workflow, onStop, onRunAgain }) {
  const [selected, setSelected] = useState(null);
  const flowBox = useRef(null);
  const vertical = useNarrow(flowBox);

  const { nodes, edges } = useMemo(
    () => buildGraph(workflow, state, selected, vertical),
    [workflow, state, selected, vertical],
  );

  if (!workflow) return <p className="muted">Loading the workflow…</p>;

  return (
    <section className="card stack" aria-label="Workflow">
      <div className="row-between">
        <div className="h3">Workflow</div>
        <RunStatus state={state} onStop={onStop} onRunAgain={onRunAgain} />
      </div>

      <div className={`flow-box ${vertical ? 'is-vertical' : ''}`} ref={flowBox}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={NODE_TYPES}
          onNodeClick={(_, node) => setSelected((current) => (current === node.id ? null : node.id))}
          fitView
          fitViewOptions={{ padding: 0.12 }}
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable
          zoomOnScroll={false}
          panOnScroll={false}
          preventScrolling={false}
          proOptions={{ hideAttribution: true }}
          minZoom={0.2}
          maxZoom={1.2}
        >
          <Background gap={18} size={1} />
          <FitViewOnResize boxRef={flowBox} layout={vertical} />
        </ReactFlow>
      </div>

      <NowLine state={state} />
      {selected ? (
        <NodeDetails id={selected} state={state} workflow={workflow} onClose={() => setSelected(null)} />
      ) : (
        <p className="muted small">Click an agent to see its input, output and activity.</p>
      )}
    </section>
  );
}

/** One line on what happens now (or how the run ended), from the latest events. */
function NowLine({ state }) {
  const active = activeNodeId(state);
  let title;
  let line;
  if (isFinished(state)) {
    title = {
      completed: 'Analysis complete', needs_review: 'Analysis complete, please check it', failed: 'The run failed',
      rejected: 'The run stopped', cancelled: 'You stopped the run',
    }[state.status];
    if (isUnanswerable(state)) title = 'Not possible with this data';
    line = [
      state.result?.total_tokens && `${formatNumber(state.result.total_tokens)} tokens`,
      state.result?.cost_estimate_usd > 0 && `≈ ${formatCost(state.result.cost_estimate_usd)}`,
    ].filter(Boolean).join(' · ');
  } else if (state.stopping) {
    title = 'Stopping';
    line = 'Ending the run';
  } else if (active) {
    title = shortName(active);
    line = state.nodes[active].status === 'awaiting_approval' ? 'Waiting for your review below' : state.nodes[active].activity || 'Working…';
  } else if (state.status === 'pending' && !state.startedAt) {
    title = 'Queued';
    line = 'Waiting for a free worker';
  } else {
    title = 'Working';
    line = 'Moving to the next step';
  }
  return (
    <p className="now-line" aria-live="polite">
      <b>{title}</b>
      {line && <span className="muted"> · {line}</span>}
    </p>
  );
}

/** True while the box is narrower than NARROW_BOX (it is measured, not the window). */
function useNarrow(boxRef) {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    const box = boxRef.current;
    if (!box) return undefined;
    const observer = new ResizeObserver(([entry]) => setNarrow(entry.contentRect.width < NARROW_BOX));
    observer.observe(box);
    return () => observer.disconnect();
  }, [boxRef]);
  return narrow;
}

/** When the box gets wider or narrower, or the layout turns, the graph is fitted again to use the space. */
function FitViewOnResize({ boxRef, layout }) {
  const { fitView } = useReactFlow();
  useEffect(() => {
    const box = boxRef.current;
    if (!box) return undefined;
    let lastWidth = box.offsetWidth;
    const observer = new ResizeObserver(([entry]) => {
      const width = Math.round(entry.contentRect.width);
      if (width && width !== lastWidth) {
        lastWidth = width;
        fitView({ padding: 0.12 });
      }
    });
    observer.observe(box);
    return () => observer.disconnect();
  }, [boxRef, fitView]);
  useEffect(() => {
    // after the new positions are rendered and the box has its new height
    const timer = setTimeout(() => fitView({ padding: 0.12 }), 50);
    return () => clearTimeout(timer);
  }, [layout, fitView]);
  return null;
}

/** The time and the status of the run: a button that stops it while it works, a plain pill once it
 * ended (with Run again next to a result; without a result the card below offers it). */
function RunStatus({ state, onStop, onRunAgain }) {
  const [now, setNow] = useState(Date.now());
  const running = state.startedAt && !isFinished(state);
  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);

  let time = '';
  if (state.result?.duration_ms != null) time = formatDuration(state.result.duration_ms);
  else if (running) time = formatDuration(now - Date.parse(state.startedAt));
  return (
    <div className="row-gap wrap run-state">
      {time && <span className="muted small tabular">{time}</span>}
      {!isFinished(state) ? (
        <RunStatusButton status={state.status} stopping={state.stopping} onStop={onStop} />
      ) : isUnanswerable(state) ? (
        <StatusPill status="skipped" label="Not possible" />
      ) : (
        <StatusPill status={state.status} />
      )}
      {onRunAgain && isFinished(state) && insightReport(state) && (
        <RunAgainButton onRunAgain={() => onRunAgain()} title="A new calculation of the same question; this result stays" />
      )}
    </div>
  );
}

// -- graph ---------------------------------------------------------------------------------------

function buildGraph(workflow, state, selectedId, vertical) {
  if (!workflow) return { nodes: [], edges: [] };
  const nodes = [];
  const edges = [];
  orderedNodes(workflow).forEach((node, row) => {
    const status = nodeStatus(state, node.id);
    nodes.push({
      id: node.id,
      type: 'step',
      ...NODE_SIZE,
      position: vertical ? { x: 0, y: row * ROW_HEIGHT } : { x: row * COLUMN_WIDTH, y: 0 },
      selected: node.id === selectedId,
      data: { name: shortName(node.id, node.label), status, line: nodeLine(state, node.id, status), checkpoint: false },
    });
    if (node.checkpoint) {
      const cp = node.checkpoint;
      const cpStatus = reviewStatus(state, node.id);
      nodes.push({
        id: cp.id,
        type: 'step',
        ...NODE_SIZE,
        position: vertical ? { x: CHECKPOINT_X, y: row * ROW_HEIGHT } : { x: row * COLUMN_WIDTH, y: CHECKPOINT_Y },
        selected: cp.id === selectedId,
        data: { name: cp.label, status: cpStatus, line: checkpointLine(state, node.id, cpStatus), checkpoint: true },
      });
      const what = node.id === 'orchestrator' ? 'Plan' : 'SQL';
      const [out, into] = vertical ? ['out-right', 'in-left'] : ['out-bottom', 'in-top'];
      edges.push(edge(`${node.id}-${cp.id}`, node.id, cp.id, out, into, what, reviewEdgeStatus(state, node.id)));
    }
  });
  for (const e of workflow.edges) {
    const [out, into] = vertical ? ['out-bottom', 'in-top'] : ['out-right', 'in-left'];
    edges.push(edge(e.id, e.source, e.target, out, into, e.label, edgeStatus(state, e)));
  }
  return { nodes, edges };
}

function edge(id, source, target, sourceHandle, targetHandle, label, status) {
  return {
    id,
    source,
    target,
    sourceHandle,
    targetHandle,
    label,
    type: 'smoothstep',
    animated: status === 'flowing', // moving dashes: data is on its way and the target works with it
    className: `edge-${status}`,
    markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14, color: EDGE_COLORS[status] },
    focusable: false,
  };
}

function nodeLine(state, id, status) {
  const node = state.nodes[id];
  if (status === 'pending') return 'Waiting';
  if (status === 'awaiting_approval') return 'Paused for your review';
  if (status === 'running') return node.activity || 'Working…';
  return localTimes(node.summary || node.error || '');
}

function checkpointLine(state, nodeId, status) {
  if (status === 'awaiting_approval') return 'Needs your approval';
  const decided = state.approvals.filter((a) => a.nodeId === nodeId && a.decision);
  if (status === 'completed' && state.nodes[nodeId]?.reusedFrom) return 'Approved earlier';
  if (status === 'completed') return decided.length > 1 ? `Approved after ${decided.length - 1} rejection(s)` : 'Approved';
  if (status === 'rejected') return 'Rejected';
  if (status === 'cancelled') return 'Stopped';
  if (status === 'skipped') return 'Not needed';
  return nodeId === 'orchestrator' ? 'Waits for the plan' : 'Waits for the SQL';
}

/** One workflow node, n8n style: an icon tile with its status, the name and one line below. */
function StepNode({ id, data, selected }) {
  const Icon = nodeIcon(id);
  const badge = { completed: '✓', awaiting_approval: '!', needs_review: '!', failed: '×', rejected: '×' }[data.status];
  return (
    <div className={`flow-node s-${data.status} ${selected ? 'is-selected' : ''}`}>
      <Handle type="target" position={Position.Top} id="in-top" isConnectable={false} />
      <Handle type="target" position={Position.Left} id="in-left" isConnectable={false} />
      {!data.checkpoint && (
        <>
          <Handle type="source" position={Position.Right} id="out-right" isConnectable={false} />
          <Handle type="source" position={Position.Bottom} id="out-bottom" isConnectable={false} />
        </>
      )}
      <div className="tile">
        <span className="tile-ring" aria-hidden="true" />
        <Icon size={26} strokeWidth={1.8} />
        {badge && (
          <span className="tile-badge" aria-hidden="true">
            {badge}
          </span>
        )}
      </div>
      <div className="flow-node-name">{data.name}</div>
      <div className="flow-node-line">{data.line}</div>
      <span className="sr-only">Status: {data.status.replace('_', ' ')}</span>
    </div>
  );
}

const NODE_TYPES = { step: StepNode };
const EDGE_COLORS = { idle: 'var(--bd)', flowing: 'var(--run)', done: 'var(--ok)' };

// -- details of the selected node ---------------------------------------------------------------------

function NodeDetails({ id, state, workflow, onClose }) {
  const agent = workflow.nodes.find((n) => n.id === id);
  const checkpointOf = workflow.nodes.find((n) => n.checkpoint?.id === id);

  if (checkpointOf) {
    const approvals = state.approvals.filter((a) => a.nodeId === checkpointOf.id);
    return (
      <section className="details" aria-label="Selected step">
        <div className="row-gap wrap">
          <b>{checkpointOf.checkpoint.label}</b>
          <StatusPill status={reviewStatus(state, checkpointOf.id)} />
          <CloseDetails onClose={onClose} />
        </div>
        <p className="muted">{checkpointOf.checkpoint.description}</p>
        {approvals.length === 0 && (
          <p className="small">
            {state.nodes[checkpointOf.id]?.reusedFrom
              ? `Reviewed in calculation ${state.nodes[checkpointOf.id].reusedFrom}, which this run continues.`
              : 'Nothing to review yet.'}
          </p>
        )}
        <ol className="plain-list">
          {approvals.map((a) => (
            <li key={a.seq}>
              Attempt {a.attempt}:{' '}
              {a.kind === 'plan_approval'
                ? `plan with ${a.plan?.steps?.length ?? 0} steps`
                : `${a.queries.length} ${a.queries.length === 1 ? 'query' : 'queries'}`}
              {' · '}
              {a.decision ? (a.decision.approved ? 'approved' : `rejected${a.decision.feedback ? `: “${a.decision.feedback}”` : ''}`) : 'waiting for you'}
            </li>
          ))}
        </ol>
      </section>
    );
  }

  const node = state.nodes[id] ?? {};
  const status = nodeStatus(state, id);
  const logs = state.logs.filter((log) => log.nodeId === id);
  const duration = node.finishedAt && node.startedAt ? Date.parse(node.finishedAt) - Date.parse(node.startedAt) : null;

  return (
    <section className="details" aria-label="Selected step">
      <div className="row-gap wrap">
        <b>{agent?.label ?? id}</b>
        <StatusPill status={status} />
        {node.attempt > 1 && <span className="muted small">attempt {node.attempt}</span>}
        <CloseDetails onClose={onClose} />
      </div>
      <p className="muted">{agent?.description}</p>
      {node.reusedFrom && (
        <p className="small">Reused from calculation {node.reusedFrom}: this step finished there and was not run again.</p>
      )}

      {node.error && <p className="error-text">{localTimes(node.error)}</p>}
      {node.summary && (
        <div>
          <div className="label">Output</div>
          <p>{node.summary}</p>
        </div>
      )}
      {node.input && (
        <details className="disclosure">
          <summary>Input this agent received</summary>
          <ValueView value={node.input} />
        </details>
      )}
      {(duration != null || node.tokens > 0) && (
        <p className="muted small">
          {[duration != null && formatDuration(duration), node.tokens > 0 && `${formatNumber(node.tokens)} tokens`]
            .filter(Boolean)
            .join(' · ')}
        </p>
      )}

      {logs.length > 0 && (
        <div>
          <div className="label">Activity</div>
          <ol className="activity">
            {logs.map((log) => (
              <li key={log.seq} className={log.level === 'warning' ? 'is-warning' : ''}>
                <span className="activity-time tabular">{state.startedAt ? clock(state.startedAt, log.at) : ''}</span>
                <span>{log.message}</span>
              </li>
            ))}
          </ol>
        </div>
      )}
      {status === 'pending' && <p className="small muted">This agent has not started yet.</p>}
    </section>
  );
}

function CloseDetails({ onClose }) {
  return (
    <button type="button" className="icon-btn details-close" onClick={onClose} aria-label="Close step details">
      <CloseIcon size={16} />
    </button>
  );
}

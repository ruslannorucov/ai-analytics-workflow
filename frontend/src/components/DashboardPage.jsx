import { useCallback, useEffect, useRef, useState } from 'react';

import { getDashboard } from '../api/client';
import { longDay, shortDay, suggestions } from '../state/dashboard';
import { useDashboardChat } from '../state/useDashboardChat';
import ChatLauncher from './ChatLauncher';
import ChatPanel from './ChatPanel';
import DashboardView from './DashboardView';
import Header from './Header';
import { Notice } from './Notice';

/**
 * A dashboard on a page of its own: nothing but its numbers, and its chat behind the robot
 * button. The chat answers from these numbers; a new analysis it starts opens on its own
 * page (onAnalysis). `open` is { id, day }, day null: the latest one.
 */
export default function DashboardPage({ open, title, theme, onTheme, onMenu, onDay, onAnalysis, onLoaded }) {
  const [view, setView] = useState(null);
  const [error, setError] = useState(null);
  const [scope, setScope] = useState(null); // the branch chosen on screen, null: all
  const [chatOpen, setChatOpen] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const { id, day } = open;

  useEffect(() => {
    let current = true;
    setError(null);
    getDashboard(id, day)
      .then((loaded) => {
        if (!current) return;
        setView(loaded);
        onLoaded();
      })
      .catch((err) => {
        if (current) setError(err.message);
      });
    return () => {
      current = false;
    };
  }, [id, day, attempt, onLoaded]);

  const loading = Boolean(view) && !error && view.numbers.day !== (day ?? view.latest_day);
  const shownDay = view?.numbers.day ?? null;
  const chat = useDashboardChat(id, shownDay);

  // An analysis that has started opens at once, whether by the button or by a "yes" in the chat.
  const { send, accept, retry, resend, unlock } = chat;
  const here = useRef(true);
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false; // the user left this page: a late answer must not take them away again
    };
  }, []);
  const follow = useCallback(
    async (answer) => {
      const analysisId = (await answer)?.details?.analysis_id;
      if (analysisId && here.current) onAnalysis(analysisId);
    },
    [onAnalysis],
  );

  return (
    <>
      <main className="main">
        <Header title={view?.title ?? title} section="Dashboards" theme={theme} onTheme={onTheme} onMenu={onMenu} />
        <div className="main-scroll">
          {error && (
            <div className="dash">
              <Notice tone="bad">
                {error}{' '}
                <button type="button" className="link-btn" onClick={() => (day ? onDay(null) : setAttempt((n) => n + 1))}>
                  {day ? 'Open the latest day' : 'Try again'}
                </button>
              </Notice>
            </div>
          )}
          {!view && !error && (
            <div className="dash">
              <p className="muted" role="status">
                Preparing the numbers{day ? ` of ${longDay(day)}` : ''}… The first visit of a day takes a few seconds.
              </p>
            </div>
          )}
          {view && <DashboardView view={view} scope={scope} onScope={setScope} onDay={onDay} loading={loading} />}
        </div>
        {view && !chatOpen && <ChatLauncher wiggle={0} title="Ask about this dashboard" onOpen={() => setChatOpen(true)} />}
      </main>
      {view && chatOpen && (
        <ChatPanel
          key={shownDay}
          chat={chat}
          title="Ask about this dashboard"
          subtitle={`${longDay(shownDay)}${scope ? `, ${scope}` : ''}`}
          placeholder="Ask about these numbers…"
          basis="on the dashboard"
          invitation={`I answer from the numbers of ${shortDay(shownDay)} on this page. When a question needs a new analysis, I ask you first.`}
          suggestions={suggestions(view.numbers)}
          onSend={(text, editOf = null) => follow(send(text, { shown: scope, editOf }))}
          onAccept={(offer) => follow(accept(offer))}
          onRetry={(message) => follow(retry(message, scope))}
          onResend={() => follow(resend())}
          onUnlock={(code) => follow(unlock(code))}
          onOpenAnalysis={onAnalysis}
          onClose={() => setChatOpen(false)}
        />
      )}
    </>
  );
}

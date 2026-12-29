import { useEffect, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import type { ClaudeJob, CodeJob, HermesJob, QuizInfo, ReviewInfo } from '../api/types';
import { send } from '../api/socket';
import { useHud } from '../store';
import { CloseIcon, iconBtn } from './Panels';

// The board on the left: the coding agent's live job, Claude or Hermes working through a job, a quiz,
// or a document review.
// One at a time; the newest replaces the last. Closed with ✕ (a quiz hands its result back first).

const box: CSSProperties = {
  position: 'absolute', left: 48, top: 96, zIndex: 4, width: 520, maxHeight: 700, boxSizing: 'border-box',
  border: '1px solid rgba(143,208,255,0.75)', background: 'rgba(5,9,15,0.94)', boxShadow: 'var(--halo)',
  display: 'flex', flexDirection: 'column', pointerEvents: 'auto',
};
const label: CSSProperties = { fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)' };
const body: CSSProperties = { fontSize: 12, lineHeight: '19px', color: 'var(--ink-body)' };
const ink: CSSProperties = { fontSize: 13, lineHeight: '20px', color: 'var(--ink)' };
const GOOD = '#5fe0a0', WARN = '#ffc15e', BAD = 'var(--accent)';
const FILE_MARK: Record<string, [string, string]> = {
  waiting: ['○', 'var(--ink-label)'], writing: ['✎', 'var(--ink)'], done: ['✓', GOOD], fixing: ['↻', WARN],
  skipped: ['–', 'var(--ink-label)'], failed: ['✕', BAD], broken: ['!', BAD],
};

function Head({ title, right, onClose }: { title: string; right?: string; onClose: () => void }) {
  return (
    <div style={{ flex: 'none', display: 'flex', alignItems: 'center', gap: 12, height: 44, padding: '0 4px 0 16px', borderBottom: '1px solid var(--line-soft)' }}>
      <span style={{ ...label, flex: 1, minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{title}</span>
      {right && <span style={{ ...label, fontVariantNumeric: 'tabular-nums' }}>{right}</span>}
      <button type="button" onClick={onClose} aria-label="Close" style={iconBtn}><CloseIcon /></button>
    </div>
  );
}

function Code({ job, close }: { job: CodeJob; close: () => void }) {
  const here = job.phases.indexOf(job.status);
  const at = here >= 0 ? here : job.finished ? job.phases.length : -1;
  const fin = job.status === 'done' ? GOOD : job.status === 'failed' ? BAD : WARN;
  return (
    <>
      <Head title={job.title.toUpperCase()} right={`${job.seconds}s`} onClose={close} />
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: '14px 16px 16px', overflowY: 'auto' }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 14px', ...label }}>
          {job.phases.map((p, i) => (
            <span key={p} style={{ color: i < at ? GOOD : i === at ? 'var(--ink)' : 'var(--ink-muted)' }}>{i <= at ? '●' : '○'} {p.toUpperCase()}</span>
          ))}
          {job.finished && <span style={{ color: fin }}>● {job.status.toUpperCase()}</span>}
        </div>
        <div><span style={label}>REQUEST </span><span style={ink}>{job.request}</span></div>
        {job.summary && <div style={{ ...ink, borderLeft: '2px solid var(--accent)', paddingLeft: 10 }}>{job.summary}</div>}
        {job.files.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span style={label}>FILES</span>
            {job.files.map((f) => {
              const [mark, c] = FILE_MARK[f.state] || ['·', 'var(--ink-label)'];
              return (
                <div key={f.path} style={{ ...body, display: 'flex', gap: 8 }}>
                  <span style={{ color: c, width: 12, flex: 'none' }}>{mark}</span>
                  <span><span style={{ color: 'var(--ink)' }}>{f.path}</span> {f.new ? 'new ' : ''}{f.what}</span>
                </div>
              );
            })}
          </div>
        )}
        {job.steps.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span style={label}>STEPS · NEWEST FIRST</span>
            {job.steps.map((s, i) => (
              <div key={i} style={{ ...body, display: 'flex', gap: 10 }}>
                <span style={{ flex: '0 0 48px', color: 'var(--ink-label)', fontVariantNumeric: 'tabular-nums', textAlign: 'right' }}>{s.t.toFixed(1)}s</span>
                <span>{s.msg}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  );
}

const JOB_PHASES = ['thinking', 'working', 'writing'];

/** The answer as it streams: headings, bullets and paragraphs, without the markdown marks. */
function Answer({ text }: { text: string }) {
  const lines = text.replace(/\*\*(.+?)\*\*/g, '$1').replace(/`([^`]+)`/g, '$1').split('\n');
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {lines.map((raw, i) => {
        const line = raw.trimEnd();
        if (!line.trim()) return null;
        const head = /^#{1,6}\s+(.*)$/.exec(line);
        if (head) return <span key={i} style={{ ...label, color: 'var(--ink)', marginTop: 6 }}>{head[1].toUpperCase()}</span>;
        const bullet = /^(\s*)([-*•]|\d+[.)])\s+(.*)$/.exec(line);
        if (bullet) {
          return (
            <div key={i} style={{ ...body, display: 'flex', gap: 8, paddingLeft: Math.min(bullet[1].length, 6) * 4 }}>
              <span style={{ color: 'var(--accent)', flex: 'none' }}>{/\d/.test(bullet[2]) ? bullet[2] : '›'}</span>
              <span>{bullet[3]}</span>
            </div>
          );
        }
        return <span key={i} style={i === 0 ? ink : body}>{line}</span>;
      })}
    </div>
  );
}

/** Hermes stopped before a command that could do harm. Nothing runs until one of these is pressed. */
function Approval({ ask }: { ask: NonNullable<HermesJob['approval']> }) {
  return (
    <div role="alert" style={{ display: 'flex', flexDirection: 'column', gap: 8, padding: 12, border: `1px solid ${WARN}` }}>
      <span style={{ ...label, color: WARN }}>HERMES WANTS TO RUN THIS{ask.why ? ` · ${ask.why.toUpperCase()}` : ''}</span>
      <code style={{ ...ink, fontFamily: 'var(--font-mono, monospace)', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 160, overflowY: 'auto' }}>{ask.command}</code>
      <div style={{ display: 'flex', gap: 8 }}>
        <button type="button" className="jv-chip" onClick={() => send({ type: 'hermes.approve', yes: true })}>ALLOW ONCE</button>
        <button type="button" className="jv-chip" onClick={() => send({ type: 'hermes.approve', yes: false })}>DENY</button>
        <span style={{ ...label, alignSelf: 'center', fontWeight: 400 }}>Denied after 5 minutes</span>
      </div>
    </div>
  );
}

function Job({ job, stop, approval, close }: { job: ClaudeJob; stop: 'claude.cancel' | 'hermes.cancel'; approval?: HermesJob['approval']; close: () => void }) {
  const scroller = useRef<HTMLDivElement>(null);
  const here = job.status === 'loading' ? 0 : JOB_PHASES.indexOf(job.status);
  const fin = job.status === 'done' ? GOOD : job.status === 'failed' ? BAD : WARN;
  // Follow the answer as it is written, unless the user has scrolled up to read.
  useEffect(() => {
    const el = scroller.current;
    if (el && !job.finished && el.scrollHeight - el.scrollTop - el.clientHeight < 120) el.scrollTop = el.scrollHeight;
  }, [job.text, job.finished]);
  return (
    <>
      <Head title={job.title.toUpperCase()} right={`${job.seconds}s`} onClose={close} />
      <div ref={scroller} style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: '14px 16px 16px', overflowY: 'auto' }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '6px 14px', ...label }}>
          {job.finished
            ? <span style={{ color: fin }}>● {job.status.toUpperCase()}</span>
            : (job.status === 'loading' ? ['loading'] : JOB_PHASES).map((p, i) => (
              <span key={p} style={{ color: i === here ? 'var(--accent)' : 'var(--ink-muted)', animation: i === here ? 'blink 1.4s ease-in-out infinite' : undefined }}>
                {i === here ? '●' : '○'} {p.toUpperCase()}
              </span>
            ))}
          {job.camera && <span style={{ color: 'var(--ink-label)' }}>◉ CAMERA</span>}
          {!job.finished && (
            <button type="button" className="jv-chip" onClick={() => send({ type: stop })} style={{ marginLeft: 'auto', height: 26 }}>STOP</button>
          )}
        </div>
        <div><span style={label}>BRIEF </span><span style={ink}>{job.brief}</span></div>
        {approval && <Approval ask={approval} />}
        {job.text && (
          <div style={{ borderLeft: `2px solid ${job.status === 'failed' ? BAD : 'var(--accent)'}`, paddingLeft: 10 }}>
            {job.status === 'failed' ? <span style={{ ...ink, color: BAD }}>{job.text}</span> : <Answer text={job.text} />}
          </div>
        )}
        {job.steps.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span style={label}>STEPS · NEWEST FIRST</span>
            {job.steps.map((s, i) => (
              <div key={i} style={{ ...body, display: 'flex', gap: 10 }}>
                <span style={{ flex: '0 0 48px', color: 'var(--ink-label)', fontVariantNumeric: 'tabular-nums', textAlign: 'right' }}>{s.t.toFixed(1)}s</span>
                <span>{s.msg}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  );
}

function Quiz({ quiz, close }: { quiz: QuizInfo; close: () => void }) {
  const [text, setText] = useState('');
  const field = useRef<HTMLInputElement>(null);
  const next = useRef<HTMLButtonElement>(null);
  const r = quiz.result;
  useEffect(() => { setText(''); field.current?.focus(); }, [quiz.i]);
  useEffect(() => { if (r) next.current?.focus(); }, [r]);
  const last = quiz.i >= quiz.total - 1;
  const answer = (given: string) => { if (!r) send({ type: 'quiz.answer', given }); };
  return (
    <>
      <Head title={`QUIZ // ${(quiz.topic || 'quiz').toUpperCase()}`} right={`${quiz.i + 1} / ${quiz.total}`} onClose={close} />
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: '14px 16px 16px' }}>
        <span style={{ fontSize: 16, lineHeight: '24px', fontWeight: 600, color: 'var(--ink)' }}>{quiz.question}</span>
        {quiz.options.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {quiz.options.map((o) => {
              const picked = r?.given === o, right = r && r.answer === o;
              return (
                <button key={o} type="button" disabled={!!r} onClick={() => answer(o)} className="jv-chip"
                  style={{ height: 'auto', minHeight: 36, padding: '8px 12px', textAlign: 'left', letterSpacing: '0.02em', fontWeight: 500, fontSize: 13,
                    borderColor: right ? GOOD : picked ? BAD : undefined, opacity: r && !picked && !right ? 0.55 : 1 }}>{o}</button>
              );
            })}
          </div>
        ) : (
          <form style={{ display: 'flex', gap: 8 }} onSubmit={(e) => { e.preventDefault(); answer(text); }}>
            <input ref={field} className="jv-input" type="text" placeholder="Your answer" value={text} disabled={!!r} onChange={(e) => setText(e.target.value)} autoComplete="off" style={{ flex: 1 }} />
            <button type="submit" className="jv-chip" disabled={!!r}>ANSWER</button>
          </form>
        )}
        {r && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span style={{ ...ink, color: r.correct === true ? GOOD : r.correct === false ? BAD : WARN }}>
              {r.correct === true ? '✓  Correct' : r.correct === false ? `✕  ${r.answer}` : '…  Noted. I’ll go over this one with you.'}
            </span>
            {r.note && <span style={body}>{r.note}</span>}
            <div><button ref={next} type="button" className="jv-chip" onClick={() => send({ type: 'quiz.next' })}>{last ? 'FINISH →' : 'NEXT →'}</button></div>
          </div>
        )}
      </div>
    </>
  );
}

const SEV: Record<string, [string, string]> = { serious: ['SERIOUS', BAD], caution: ['CAUTION', WARN], note: ['NOTE', 'var(--ink-label)'] };

function Review({ review, close }: { review: ReviewInfo; close: () => void }) {
  return (
    <>
      <Head title={`REVIEW // ${review.title.toUpperCase()}`} onClose={close} />
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: '14px 16px 16px', overflowY: 'auto' }}>
        {review.summary && <span style={ink}>{review.summary}</span>}
        {review.findings.map((f, i) => {
          const [name, c] = SEV[f.severity] || SEV.note;
          return (
            <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: 4, borderLeft: `2px solid ${c}`, paddingLeft: 10 }}>
              <span style={{ ...label, color: c }}>{name}{f.heading ? ` · ${f.heading.toUpperCase()}` : ''}</span>
              {f.detail && <span style={body}>{f.detail}</span>}
              {f.quote && <span style={{ ...body, fontStyle: 'italic', color: 'var(--ink-label)' }}>“{f.quote}”</span>}
              {f.suggestion && <span style={{ ...body, color: 'var(--ink)' }}>→ {f.suggestion}</span>}
            </div>
          );
        })}
        {review.unclear.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span style={label}>UNCLEAR</span>
            {review.unclear.map((u, i) => <span key={i} style={body}>· {u}</span>)}
          </div>
        )}
      </div>
    </>
  );
}

export function BoardPanel() {
  const board = useHud((s) => s.board);
  if (!board) return null;
  const close = () => {
    if (board.kind === 'quiz') send({ type: 'quiz.close' }); // hands back what was answered
    else {
      const job = board.kind === 'claude' ? board.claude : board.kind === 'hermes' ? board.hermes : board.kind === 'code' ? board.code : null;
      send({ type: 'board.closed', kind: board.kind, run: job?.run || '' });
    }
    useHud.setState({ board: null });
  };
  return (
    <div className="in" data-card="board" style={box}>
      {board.kind === 'code' && <Code job={board.code} close={close} />}
      {board.kind === 'claude' && <Job job={board.claude} stop="claude.cancel" close={close} />}
      {board.kind === 'hermes' && <Job job={board.hermes} stop="hermes.cancel" approval={board.hermes.approval} close={close} />}
      {board.kind === 'quiz' && <Quiz quiz={board.quiz} close={close} />}
      {board.kind === 'review' && <Review review={board.review} close={close} />}
    </div>
  );
}

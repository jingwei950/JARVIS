// Sample agents for the design preview and `?agents=demo`: no Python needed.
import { useHud } from '../store';
import { AGENT_PHASES, type AgentInfo, type CrewAgent } from '../api/types';

const STEPS: Record<string, [string, string][]> = {
  read: [['READ', 'jarvis/engine/cards.py'], ['GREP', '"weather" in hud/src'], ['READ', 'hud/src/components/Report.tsx']],
  plan: [['TODO', '4 steps'], ['READ', 'hud/src/api/types.ts']],
  edit: [['EDIT', 'hud/src/components/Report.tsx'], ['EDIT', 'jarvis/engine/cards.py'], ['WRITE', 'tests/test_cards.py']],
  test: [['BASH', 'pytest -q'], ['BASH', 'npm run typecheck'], ['BASH', 'ruff check .']],
  ship: [['BASH', 'git commit'], ['BASH', 'git push -u origin'], ['PR', 'opened']],
};

function agent(id: string, title: string, brief: string, extra: Partial<AgentInfo>): AgentInfo {
  return {
    id, title, brief, repo: 'JARVIS', branch: 'jarvis/' + title.toLowerCase().replace(/\s+/g, '-'),
    status: 'running', phase: 'read', action: '', started: 0, seconds: 0, files: 0, added: 0, removed: 0,
    tests: null, tokens: 0, cost: 0, steps: [], result: '', pr: '', ...extra,
  };
}

export function startAgentsDemo(): () => void {
  const t0 = Date.now() / 1000;
  const items: AgentInfo[] = [
    agent('A-01', 'WEATHER CARD', 'Add a three-day forecast row under today on the weather widget.', { phase: 'edit', started: t0 - 194, files: 3, added: 86, removed: 12, tokens: 61200, cost: 0.42 }),
    agent('A-02', 'NEWS SOURCES', 'Let the news routine read from a list of feeds in settings.', { phase: 'test', started: t0 - 412, files: 5, added: 141, removed: 37, tests: { passed: 38, total: 41 }, tokens: 118400, cost: 0.88 }),
    agent('A-03', 'TELEGRAM VOICE', 'Transcribe Telegram voice notes before JARVIS answers them.', { phase: 'read', started: t0 - 41, tokens: 9800, cost: 0.06 }),
    agent('A-04', 'MORNING BRIEF', 'Add calendar events to the opening briefing.', { status: 'done', phase: 'ship', seconds: 506, files: 4, added: 112, removed: 20, tests: { passed: 52, total: 52 }, tokens: 140100, cost: 1.12, pr: '15', result: 'Briefing now reads today\'s first three events. Tests added for empty and all-day days.' }),
    agent('A-05', 'STOCK ALERTS', 'Watch NVDA and AAPL and tell me when either moves more than 3 percent in a day. Use the stock quote plugin, no new keys.', { status: 'awaiting', phase: 'read' }),
    agent('A-06', 'SLEEP TIMER', 'Let me say "sleep in 20 minutes".', { status: 'queued', phase: 'read' }),
  ];
  // A little history so the logs aren't empty at the start.
  for (const a of items) {
    if (a.status !== 'running') continue;
    const seq = [...STEPS.read, ...STEPS.plan, ...(a.phase === 'read' ? [] : STEPS.edit), ...(a.phase === 'test' ? STEPS.test : [])];
    a.steps = seq.slice(-10).map(([tool, detail], i, all) => ({ t: t0 - (all.length - i) * 12, tool, detail }));
    a.action = a.steps.length ? `${a.steps[a.steps.length - 1].tool} ${a.steps[a.steps.length - 1].detail}` : '';
  }
  let tick = 0;
  const push = () => useHud.getState().apply({ type: 'agents', open: true, agents: items.map((a) => ({ ...a, steps: [...a.steps] })), done_today: 7 });

  const step = () => {
    tick++;
    const now = Date.now() / 1000;
    for (const a of items) {
      if (a.status !== 'running') continue;
      const list = STEPS[a.phase];
      const [tool, detail] = list[tick % list.length];
      a.action = `${tool} ${detail}`;
      a.steps = [...a.steps.slice(-11), { t: now, tool, detail }];
      a.tokens += 900 + (tick % 5) * 300;
      a.cost = +(a.cost + 0.01).toFixed(2);
      if (a.phase === 'edit' && tick % 2 === 0) { a.added += 7; a.removed += 2; if (tick % 6 === 0) a.files++; }
      if (a.phase === 'test' && a.tests && a.tests.passed < a.tests.total && tick % 3 === 0) a.tests.passed++;
      // Move on to the next phase now and then, and finish with a PR.
      if (tick % 9 === 0) {
        const i = AGENT_PHASES.indexOf(a.phase);
        if (i < AGENT_PHASES.length - 1) {
          a.phase = AGENT_PHASES[i + 1];
          if (a.phase === 'test' && !a.tests) a.tests = { passed: 0, total: 24 };
          if (a.phase === 'edit' && !a.files) a.files = 1;
        } else {
          a.status = 'done'; a.seconds = now - a.started; a.pr = String(16 + Number(a.id.slice(2)));
          a.result = 'Done and tested. Branch pushed and a pull request opened.';
        }
      }
    }
    // Keep the board alive: a finished agent's slot restarts the queued one.
    if (tick % 30 === 0) {
      const q = items.find((a) => a.status === 'queued');
      if (q) { q.status = 'running'; q.started = now; q.action = 'READ CLAUDE.md'; }
    }
    if (tick % 60 === 0) {
      const t0b = Date.now() / 1000;
      items.forEach((a, i) => { if (a.status === 'done' && a.id !== 'A-04') Object.assign(a, agent(a.id, a.title, a.brief, { started: t0b - i * 30 })); });
    }
    push();
  };
  push();
  const timer = window.setInterval(step, 1400);
  return () => window.clearInterval(timer);
}

export function crewDemo(): CrewAgent[] {
  const t = Date.now() / 1000;
  const log = (...lines: string[]) => lines.map((text, i) => ({ t: t - i * 1900 - 300, text }));
  return [
    { id: 'chrono', name: 'CHRONO', role: 'calendar', color: '#4c9bff', status: 'working', now: 'Moving the Lumiere sync to 4 PM',
      facts: [['NEXT', '4:00 PM'], ['TODAY', '6'], ['FREE', '1h 30m']], uses: ['GOOGLE CALENDAR', 'REMINDERS', 'GMAIL'],
      instructions: 'Keep my lunch and gym free. Move internal meetings before client ones. Ask before declining anything.',
      log: log('Moved Lumiere sync from 3:00 to 4:00 PM.', 'Held 12:15 to 1:15 PM for lunch.', 'Accepted the quarterly review.', 'Held 6:30 PM for the gym.') },
    { id: 'post', name: 'POST', role: 'email', color: '#ffb000', status: 'needs', now: '3 emails need you',
      facts: [['NEED YOU', '3'], ['HANDLED', '14'], ['DRAFTS', '2']], uses: ['GMAIL', 'CONTACTS', 'GOOGLE CALENDAR'],
      instructions: 'Archive newsletters, draft replies for scheduling, flag anything from the law firm or the bank.',
      log: log('Flagged the engagement letter from Harbor Law Group.', 'Drafted a reply to Lumiere about the kickoff time.', 'Archived 6 newsletters.', 'Labelled 2 GitHub notifications.') },
    { id: 'forge', name: 'FORGE', role: 'coding', color: '#ff3d6e', status: 'working', now: 'Claude Code tasks', facts: [],
      uses: ['CLAUDE CODE', 'GITHUB', 'GIT WORKTREES'], instructions: 'Work on JARVIS and my side projects. Always run the tests and open a pull request.',
      log: log('Opened PR 15: morning brief reads calendar events.', 'Started the weather card task.') },
    { id: 'nest', name: 'NEST', role: 'home', color: '#3de0a8', status: 'idle', now: 'Bedroom aircon at 24°C, purifier on auto',
      facts: [['INSIDE', '26°'], ['OUTSIDE', '31°'], ['ON', '3']], uses: ['CHU LAI', 'WEATHER'],
      instructions: 'Cool the bedroom to 24 at 10:30 PM. Turn everything off when I leave.',
      log: log('Set the bedroom aircon to 24°C.', 'Turned the study fan off.', 'Purifier to auto (PM2.5 rose).') },
    { id: 'scout', name: 'SCOUT', role: 'research', color: '#a57bff', status: 'working', now: 'Reading 5 sources on AI agents this week',
      facts: [['SOURCES', '5'], ['READ', '2'], ['NOTES', '4']], uses: ['WEB SEARCH', 'OBSIDIAN'],
      instructions: 'Each morning, three headlines on AI agents with links, saved to my vault.',
      log: log('Read the Anthropic news page.', 'Saved 4 notes to the vault.', 'Started this week\'s AI agents digest.') },
  ];
}

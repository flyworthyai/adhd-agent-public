import React, { useEffect, useMemo, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  CalendarDays,
  Check,
  ClipboardList,
  Edit3,
  Home,
  Inbox,
  ListChecks,
  Mail,
  RefreshCcw,
  Save,
  Search,
  Send,
  Settings,
  Sparkles,
  X,
} from 'lucide-react';
import './styles.css';

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  const text = await response.text();
  const data = text ? JSON.parse(text) : {};
  if (!response.ok) {
    throw new Error(data.detail || 'Erreur serveur');
  }
  return data;
}

const tabs = [
  ['brief', 'Brief', <Home size={18} />],
  ['agenda', 'Agenda', <CalendarDays size={18} />],
  ['triage', 'Triage', <ListChecks size={18} />],
  ['tasks', 'Tâches', <ClipboardList size={18} />],
  ['gmail', 'Gmail', <Mail size={18} />],
  ['synthese', 'Synthèse', <Sparkles size={18} />],
  ['config', 'Config', <Settings size={18} />],
];

function App() {
  const [tab, setTab] = useState('brief');
  return (
    <main className="app-shell">
      <header className="app-header">
        <div>
          <p className="eyebrow">Agent local</p>
          <h1>Centre de contrôle</h1>
        </div>
        <a className="ghost-link" href="/">FastAPI</a>
      </header>
      <nav className="tabbar" aria-label="Navigation">
        {tabs.map(([id, label, icon]) => (
          <TabButton key={id} active={tab === id} onClick={() => setTab(id)} icon={icon} label={label} />
        ))}
      </nav>
      {tab === 'brief' && <BriefView />}
      {tab === 'agenda' && <AgendaView />}
      {tab === 'triage' && <TriageView />}
      {tab === 'tasks' && <TasksView />}
      {tab === 'gmail' && <GmailView />}
      {tab === 'synthese' && <SyntheseView />}
      {tab === 'config' && <ConfigView />}
    </main>
  );
}

function TabButton({ active, onClick, icon, label }) {
  return (
    <button className={active ? 'tab active' : 'tab'} onClick={onClick} type="button">
      {icon}
      <span>{label}</span>
    </button>
  );
}

function BriefView() {
  const [priorities, setPriorities] = useState('');
  const [text, setText] = useState('');
  const [proposal, setProposal] = useState(null);
  const [sessionId, setSessionId] = useState('');
  const [adjustment, setAdjustment] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  async function loadSimple() {
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const data = await api(`/api/brief?priorities=${encodeURIComponent(priorities)}`);
      setText(data.text);
      setProposal(null);
      setSessionId('');
      setMessage(data.warning || 'Brief généré.');
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function startAgent() {
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const data = await api('/api/brief/agent/start', {
        method: 'POST',
        body: JSON.stringify({ priorities }),
      });
      setProposal(data.proposal);
      setSessionId(data.session_id);
      setText(data.text);
      setMessage(data.warning || 'Proposition prête.');
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function adjustAgent() {
    if (!sessionId) return;
    setLoading(true);
    setError('');
    try {
      const data = await api(`/api/brief/agent/${sessionId}/adjust`, {
        method: 'POST',
        body: JSON.stringify({ adjustment }),
      });
      setProposal(data.proposal);
      setText(data.text);
      setMessage(data.warning || 'Proposition ajustée.');
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function finalizeAgent() {
    if (!sessionId) return;
    setLoading(true);
    setError('');
    try {
      const data = await api(`/api/brief/agent/${sessionId}/finalize`, { method: 'POST' });
      setText(data.text);
      setMessage(data.warning || 'Brief validé.');
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="screen">
      <Panel title="Priorités du jour">
        <textarea value={priorities} onChange={(event) => setPriorities(event.target.value)} placeholder="Ex: faire les courses\ntraiter dossier assurance" />
        <div className="toolbar">
          <button className="secondary" type="button" onClick={loadSimple} disabled={loading}>Brief rapide</button>
          <button className="primary" type="button" onClick={startAgent} disabled={loading}><Sparkles size={18} />Agent</button>
        </div>
      </Panel>
      {sessionId && (
        <Panel title="Dialogue agent">
          <textarea value={adjustment} onChange={(event) => setAdjustment(event.target.value)} placeholder="Ex: allège la matinée, mets les courses en premier" />
          <div className="toolbar">
            <button className="secondary" type="button" onClick={adjustAgent} disabled={loading || !adjustment.trim()}>Ajuster</button>
            <button className="primary" type="button" onClick={finalizeAgent} disabled={loading}>Valider brief</button>
          </div>
        </Panel>
      )}
      {loading && <Status text="Travail agent en cours" />}
      {error && <Notice tone="bad" text={error} />}
      {message && <Notice tone="good" text={message} />}
      {proposal && <BriefCards proposal={proposal} />}
      {text && <PrePanel title="Sortie" text={text} />}
    </section>
  );
}

function BriefCards({ proposal }) {
  return (
    <div className="item-list">
      {(proposal.priorities || []).map((item, index) => (
        <article className="task-card" key={`${item.title}-${index}`}>
          <div>
            <h2>{item.title}</h2>
            <p>{item.action}</p>
            <p>{item.why}</p>
          </div>
        </article>
      ))}
      {(proposal.agenda || []).map((block, index) => (
        <article className="task-card" key={`${block.period}-${index}`}>
          <div>
            <h2>{block.period} · {block.title}</h2>
            <p>{block.duration_minutes} min · {block.reason}</p>
          </div>
        </article>
      ))}
    </div>
  );
}

function AgendaView() {
  const [day, setDay] = useState(todayIso());
  const [agenda, setAgenda] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  async function loadAgenda(nextDay = day) {
    setLoading(true);
    setError('');
    try {
      const data = await api(`/api/agenda?day=${encodeURIComponent(nextDay)}`);
      setAgenda(data);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { loadAgenda(day); }, []);

  return (
    <section className="screen">
      <div className="toolbar datebar">
        <input type="date" value={day} onChange={(event) => setDay(event.target.value)} />
        <button className="primary" type="button" onClick={() => loadAgenda(day)} disabled={loading}>Charger</button>
      </div>
      <a className="inline-link" href="/agenda/config">Choisir les agendas</a>
      {loading && <Status text="Lecture agenda" />}
      {error && <Notice tone="bad" text={error} />}
      {agenda && (
        <>
          <div className="summary-strip two">
            <Metric label="Événements" value={agenda.slots.length} />
            <Metric label="Fenêtres" value={agenda.free_windows.length} />
          </div>
          <div className="session-line">{agenda.source_label}</div>
          <Panel title="Événements">
            <CompactList items={agenda.slots.map((slot) => `${slot.period} · ${slot.title}`)} empty="Aucun événement" />
          </Panel>
          <Panel title="Fenêtres libres">
            <CompactList items={agenda.free_windows.map((window) => `${window.period} · ${window.duration_minutes} min`)} empty="Aucune fenêtre exploitable" />
          </Panel>
        </>
      )}
    </section>
  );
}

function TriageView() {
  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [editing, setEditing] = useState(null);
  const [selected, setSelected] = useState(() => new Set());
  const [createMissingLabels, setCreateMissingLabels] = useState(true);

  async function loadCurrent() {
    setLoading(true);
    setError('');
    try {
      const data = await api('/api/triage/sessions/current');
      setSession(data.session);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function syncTodoist() {
    setWorking(true);
    setError('');
    setMessage('');
    try {
      const data = await api('/api/triage/sync', { method: 'POST' });
      setSession(data.session);
      setSelected(new Set());
      setMessage(data.message || 'Todoist synchronisé.');
    } catch (err) {
      setError(err.message);
    } finally {
      setWorking(false);
    }
  }

  async function patchItem(taskId, patch) {
    if (!session) return;
    setWorking(true);
    setError('');
    try {
      await api(`/api/triage/sessions/${session.id}/items/${encodeURIComponent(taskId)}`, {
        method: 'PATCH',
        body: JSON.stringify(patch),
      });
      const data = await api(`/api/triage/sessions/${session.id}`);
      setSession(data.session);
      setMessage('Correction enregistrée.');
    } catch (err) {
      setError(err.message);
    } finally {
      setWorking(false);
    }
  }

  async function applyItems(taskIds) {
    if (!session) return;
    setWorking(true);
    setError('');
    setMessage('');
    try {
      const data = await api(`/api/triage/sessions/${session.id}/apply`, {
        method: 'POST',
        body: JSON.stringify({
          confirmed: true,
          task_ids: taskIds,
          create_missing_labels: createMissingLabels,
        }),
      });
      const blockedText = (data.blocked || []).length
        ? ` · ${data.blocked.length} bloquée(s): ${(data.blocked || []).map((item) => item.reason).join(' | ')}`
        : '';
      setMessage(`${data.message || `${data.applied} tâche(s) appliquée(s) dans Todoist.`}${blockedText}`);
      const refreshed = await api(`/api/triage/sessions/${session.id}`);
      setSession(refreshed.session);
      setSelected(new Set());
    } catch (err) {
      setError(err.message);
    } finally {
      setWorking(false);
    }
  }

  useEffect(() => { loadCurrent(); }, []);

  const stats = useMemo(() => summarizeSession(session), [session]);
  const items = session?.items || [];

  return (
    <section className="screen">
      <div className="toolbar">
        <button className="primary" type="button" onClick={syncTodoist} disabled={working}>
          <RefreshCcw size={18} />
          <span>Synchroniser Todoist</span>
        </button>
        <button className="danger" type="button" onClick={() => applyItems(Array.from(selected))} disabled={working || selected.size === 0}>
          <Send size={18} />
          <span>Appliquer sélection</span>
        </button>
      </div>
      <label className="checkline compact-check">
        <input type="checkbox" checked={createMissingLabels} onChange={(event) => setCreateMissingLabels(event.target.checked)} />
        <span>Créer les labels Todoist manquants pendant l'application</span>
      </label>

      {loading && <Status text="Chargement" />}
      {error && <Notice tone="bad" text={error} />}
      {message && <Notice tone="good" text={message} />}

      {!loading && !session && <EmptyState icon={<Inbox size={28} />} title="Aucune session" action="Synchroniser Todoist" onAction={syncTodoist} />}

      {session && (
        <>
          <div className="summary-strip">
            <Metric label="À revoir" value={stats.review} />
            <Metric label="Prêtes" value={stats.ready} />
            <Metric label="Validées" value={stats.validated} />
            <Metric label="Appliquées" value={stats.applied} />
          </div>
          <div className="session-line">Session {session.updated_at.slice(0, 16)} · {session.item_count} items</div>
          <div className="item-list">
            {items.length === 0 && <EmptyState title="Inbox vide" />}
            {items.map((item) => {
              const checked = selected.has(item.task.id);
              return (
                <article className="task-row" key={item.task.id}>
                  <label className="select-box">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(event) => {
                        const next = new Set(selected);
                        if (event.target.checked) next.add(item.task.id);
                        else next.delete(item.task.id);
                        setSelected(next);
                      }}
                    />
                  </label>
                  <button className="row-main" type="button" onClick={() => setEditing(item)}>
                    <span className="row-title">{item.task.content}</span>
                    <span className="row-meta">{item.final.project} · {(item.final.labels || []).join(' ') || 'aucun label'} · p{item.final.priority}{item.final.proposed_due ? ` · ${item.final.proposed_due}` : ''}</span>
                  </button>
                  <StatusPill status={item.status} />
                  <button className="icon-button" type="button" onClick={() => setEditing(item)} aria-label="Corriger">
                    <Edit3 size={18} />
                  </button>
                  <div className="quick-actions">
                    <button type="button" onClick={() => applyItems([item.task.id])}><Send size={16} />Appliquer</button>
                    <button type="button" onClick={() => patchItem(item.task.id, { status: 'review' })}><Search size={16} />Revoir</button>
                    <button type="button" onClick={() => patchItem(item.task.id, { status: 'ignored' })}><X size={16} />Ignorer</button>
                  </div>
                </article>
              );
            })}
          </div>
        </>
      )}

      {editing && (
        <EditSheet
          item={editing}
          onClose={() => setEditing(null)}
          onSave={async (patch) => {
            await patchItem(editing.task.id, patch);
            setEditing(null);
          }}
        />
      )}
    </section>
  );
}

function EditSheet({ item, onClose, onSave }) {
  const [project, setProject] = useState(item.final.project || 'Inbox');
  const [labels, setLabels] = useState((item.final.labels || []).join(' '));
  const [priority, setPriority] = useState(item.final.priority || 1);
  const [due, setDue] = useState(item.final.proposed_due || '');
  const [status, setStatus] = useState(item.status || 'review');

  return (
    <div className="sheet-backdrop" role="dialog" aria-modal="true">
      <div className="sheet">
        <div className="sheet-head">
          <h2>Corriger</h2>
          <button className="icon-button" type="button" onClick={onClose} aria-label="Fermer"><X size={20} /></button>
        </div>
        <p className="sheet-task">{item.task.content}</p>
        <label>Projet<input value={project} onChange={(event) => setProject(event.target.value)} /></label>
        <label>Labels<input value={labels} onChange={(event) => setLabels(event.target.value)} /></label>
        <label>Priorité<input type="number" min="1" max="4" value={priority} onChange={(event) => setPriority(event.target.value)} /></label>
        <label>Échéance<input type="date" value={due || ''} onChange={(event) => setDue(event.target.value)} /></label>
        <label>Statut
          <select value={status} onChange={(event) => setStatus(event.target.value)}>
            <option value="ready">Prêt</option>
            <option value="review">À revoir</option>
            <option value="validated">Validé localement</option>
            <option value="ignored">Ignoré</option>
          </select>
        </label>
        <section className="agent-note">
          <strong>Agent</strong>
          <p>{item.agent.reason || 'Pas de justification.'}</p>
        </section>
        <button className="primary wide" type="button" onClick={() => onSave({ project, labels, priority, proposed_due: due, status })}>
          <Save size={18} />
          <span>Enregistrer</span>
        </button>
      </div>
    </div>
  );
}

function TasksView() {
  const [scope, setScope] = useState('all');
  const [tasks, setTasks] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  async function loadTasks(nextScope = scope) {
    setLoading(true);
    setError('');
    try {
      const data = await api(`/api/tasks?scope=${encodeURIComponent(nextScope)}`);
      setTasks(data.tasks || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { loadTasks(scope); }, [scope]);

  return (
    <section className="screen">
      <div className="segmented">
        {['all', 'inbox', 'triaged'].map((value) => (
          <button key={value} className={scope === value ? 'active' : ''} type="button" onClick={() => setScope(value)}>
            {value === 'all' ? 'Tout' : value === 'inbox' ? 'Inbox' : 'Triées'}
          </button>
        ))}
      </div>
      {loading && <Status text="Chargement" />}
      {error && <Notice tone="bad" text={error} />}
      <div className="item-list">
        {tasks.map((task) => (
          <article className="task-card" key={task.id}>
            <div>
              <h2>{task.content}</h2>
              <p>{task.project} · {(task.labels || []).join(' ') || 'aucun label'} · p{task.priority}{task.due ? ` · ${task.due}` : ''}</p>
            </div>
            {task.triage ? <StatusPill status={task.triage.status} /> : <span className="pill muted">non triée</span>}
          </article>
        ))}
        {!loading && tasks.length === 0 && <EmptyState title="Rien à afficher" />}
      </div>
    </section>
  );
}

function GmailView() {
  const [scan, setScan] = useState(null);
  const [selected, setSelected] = useState(() => new Set());
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  async function loadGmail() {
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const data = await api('/api/gmail');
      setScan(data);
      setSelected(new Set((data.groups || []).filter((group) => group.section === 'now').map((group) => group.suggested_task)));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function createTasks() {
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const data = await api('/api/gmail/tasks', {
        method: 'POST',
        body: JSON.stringify({ confirmed: true, tasks: Array.from(selected) }),
      });
      setMessage(data.message || 'Action terminée.');
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="screen">
      <button className="primary" type="button" onClick={loadGmail} disabled={loading}><RefreshCcw size={18} />Analyser Gmail</button>
      {loading && <Status text="Lecture Gmail" />}
      {error && <Notice tone="bad" text={error} />}
      {message && <Notice tone="good" text={message} />}
      {scan && (
        <>
          <div className="summary-strip two">
            <Metric label="Mails lus" value={scan.read_count} />
            <Metric label="Ignorés" value={scan.noise_count} />
          </div>
          <Panel title="Actions proposées">
            <div className="item-list">
              {(scan.groups || []).map((group) => {
                const checked = selected.has(group.suggested_task);
                return (
                  <article className="task-card selectable" key={group.id}>
                    <label className="checkline">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(event) => {
                          const next = new Set(selected);
                          if (event.target.checked) next.add(group.suggested_task);
                          else next.delete(group.suggested_task);
                          setSelected(next);
                        }}
                      />
                      <span>{group.title}</span>
                    </label>
                    <p>→ {group.suggested_task}</p>
                    <p>De: {(group.senders || []).slice(0, 2).join(', ') || 'expéditeur inconnu'}</p>
                  </article>
                );
              })}
            </div>
          </Panel>
          <button className="danger" type="button" onClick={createTasks} disabled={loading || selected.size === 0}>Créer tâches Todoist</button>
          <Panel title="À savoir">
            <CompactList items={(scan.useful || []).map((item) => `${item.subject} · ${item.sender}`)} empty="Rien d'utile sans action" />
          </Panel>
        </>
      )}
    </section>
  );
}

function SyntheseView() {
  const [text, setText] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  async function generate() {
    setLoading(true);
    setError('');
    try {
      const data = await api('/api/synthese', { method: 'POST' });
      setText(data.text);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="screen">
      <button className="primary" type="button" onClick={generate} disabled={loading}><Sparkles size={18} />Générer synthèse</button>
      {loading && <Status text="Synthèse LLM" />}
      {error && <Notice tone="bad" text={error} />}
      {text && <PrePanel title="Point global" text={text} />}
    </section>
  );
}

function ConfigView() {
  const [status, setStatus] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    api('/api/config/status').then(setStatus).catch((err) => setError(err.message));
  }, []);

  return (
    <section className="screen">
      {error && <Notice tone="bad" text={error} />}
      {status && (
        <>
          <div className="summary-strip two">
            <Metric label="Dry-run" value={status.dry_run ? 'on' : 'off'} />
            <Metric label="Approval" value={status.approval_level} />
          </div>
          <Panel title="Services">
            <CompactList items={[
              `Todoist: ${status.todoist}`,
              `Gmail: ${status.gmail}`,
              `Agenda: ${status.agenda}`,
              `LLM local: ${status.local_llm ? 'actif' : 'off'}`,
              `Sensible LLM: ${status.allow_sensitive_llm ? 'autorisé' : 'manuel'}`,
            ]} />
          </Panel>
          <div className="toolbar">
            <a className="button-link" href="/config">Config</a>
            <a className="button-link" href="/agenda/config">Agendas</a>
          </div>
        </>
      )}
    </section>
  );
}

function summarizeSession(session) {
  const stats = { ready: 0, review: 0, validated: 0, applied: 0 };
  for (const item of session?.items || []) {
    if (item.status === 'ready') stats.ready += 1;
    else if (item.status === 'validated') stats.validated += 1;
    else if (item.status === 'applied') stats.applied += 1;
    else stats.review += 1;
  }
  return stats;
}

function StatusPill({ status }) {
  const label = {
    ready: 'prêt',
    review: 'à revoir',
    validated: 'validé local',
    ignored: 'ignoré',
    applied: 'appliqué',
  }[status] || 'revue';
  return <span className={`pill ${status || 'review'}`}>{label}</span>;
}

function Metric({ label, value }) {
  return <div className="metric"><strong>{value}</strong><span>{label}</span></div>;
}

function Notice({ tone, text }) {
  return <div className={`notice ${tone}`}>{text}</div>;
}

function Status({ text }) {
  return <div className="notice">{text}</div>;
}

function EmptyState({ icon, title, action, onAction }) {
  return (
    <div className="empty">
      {icon}
      <strong>{title}</strong>
      {action && <button className="primary" type="button" onClick={onAction}>{action}</button>}
    </div>
  );
}

function Panel({ title, children }) {
  return <section className="panel-lite"><h2>{title}</h2>{children}</section>;
}

function PrePanel({ title, text }) {
  return <section className="panel-lite"><h2>{title}</h2><pre className="text-output">{text}</pre></section>;
}

function CompactList({ items = [], empty = 'Rien à afficher' }) {
  if (!items.length) return <p className="muted-line">{empty}</p>;
  return <ul className="compact-list">{items.map((item, index) => <li key={`${item}-${index}`}>{item}</li>)}</ul>;
}

function todayIso() {
  const now = new Date();
  const offset = now.getTimezoneOffset();
  return new Date(now.getTime() - offset * 60000).toISOString().slice(0, 10);
}

createRoot(document.getElementById('root')).render(<App />);

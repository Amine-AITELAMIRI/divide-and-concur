import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { api, ApiError } from './api';
import type { Project, Requirement } from './types';
import './style.css';

function App() {
  const [project, setProject] = useState<Project | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function upload(file: File) {
    setBusy(true);
    setError('');
    try {
      const form = new FormData();
      form.append('file', file);
      setProject(await api<Project>('/projects', { method: 'POST', body: form }));
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : 'Upload failed.');
    } finally {
      setBusy(false);
    }
  }

  if (!project) {
    return (
      <main className="landing">
        <h1>Project Organizer</h1>
        <p>Split an assignment into tasks, linked to the exact source passage.</p>
        <label className="upload">
          <input
            type="file"
            accept="application/pdf"
            disabled={busy}
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) upload(file);
            }}
          />
          {busy ? 'Reading the PDF…' : 'Choose an assignment PDF'}
        </label>
        {error && <p className="error">{error}</p>}
      </main>
    );
  }

  return <Workspace project={project} onChange={setProject} />;
}

function Workspace({ project, onChange }: { project: Project; onChange: (p: Project) => void }) {
  const [selected, setSelected] = useState<string | null>(null);
  const requirement = project.revision.requirements.find((r) => r.id === selected) ?? null;

  return (
    <main className="workspace">
      <header>
        <h1>{project.name}</h1>
        <span className="revision">revision {project.current_revision}</span>
      </header>

      <section className="passages">
        {project.source.passages.map((passage) => (
          <p key={passage.id} className="passage">
            {passage.text}
          </p>
        ))}
      </section>

      <aside className="tasks">
        {project.revision.requirements.map((item) => (
          <button
            key={item.id}
            className={item.id === selected ? 'task active' : 'task'}
            onClick={() => setSelected(item.id)}
          >
            {item.title || item.id}
          </button>
        ))}
        {requirement && (
          <RequirementPanel project={project} requirement={requirement} onChange={onChange} />
        )}
      </aside>
    </main>
  );
}

function RequirementPanel({ project, requirement, onChange }: {
  project: Project;
  requirement: Requirement;
  onChange: (p: Project) => void;
}) {
  const [title, setTitle] = useState(requirement.title);

  async function save() {
    const revision = structuredClone(project.revision);
    const target = revision.requirements.find((r) => r.id === requirement.id);
    if (!target) return;
    target.title = title;
    const updated = await api<Project>(`/projects/${project.id}/revision`, {
      method: 'PUT',
      body: JSON.stringify({ expected_revision: project.current_revision, revision }),
    });
    onChange(updated);
  }

  return (
    <div className="panel">
      <label>
        Title
        <input value={title} onChange={(event) => setTitle(event.target.value)} />
      </label>
      <button onClick={save}>Save</button>
    </div>
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

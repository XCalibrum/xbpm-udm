// SPDX-License-Identifier: Apache-2.0
import { api, humanMessage, ui } from "@xbpm/sdk";
import { Play, Sparkles, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Advice, Problem } from "./help";
import { Status } from "./list";
import { useTexts } from "./texts";
import { Triggers } from "./triggers";

const TONE = { read: "text-success", control: "text-warning", critical: "text-danger" };

function Details({ op }) {
  const t = useTexts();
  const { send, method, path } = op.config;
  const command = send ?? (path ? `${method ?? "IPP"} ${path}` : "");
  return (
    <div className="min-w-0 flex-1">
      <p className="text-sm font-medium">
        {op.title} <span className="font-mono text-xs text-muted">{op.name}</span> <span className={`text-xs ${TONE[op.permission]}`}>{t(`level.${op.permission}`)}</span>
      </p>
      <p className="text-xs text-muted">{op.description}</p>
      {/* dokładnie to, co trafi do urządzenia: administrator zatwierdza komendę, nie tylko nazwę */}
      <p className="break-all font-mono text-xs text-muted">
        {op.type} {command}
        {op.config.body ? ` ${JSON.stringify(op.config.body)}` : ""}
        {op.config.query ? ` ${JSON.stringify(op.config.query)}` : ""}
      </p>
    </div>
  );
}

/** Próba operacji przez administratora, tym samym wykonawcą co agent. */
function TryModal({ deviceId, op, onClose }) {
  const t = useTexts();
  const { Button, Modal, TextArea } = ui;
  const [args, setArgs] = useState("{}");
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setError(null);
    setResult(null);
    let parsed;
    try {
      parsed = JSON.parse(args || "{}");
    } catch {
      return setError(t("bad_json"));
    }
    setBusy(true);
    try {
      const reply = await api(`/x/udm/devices/${deviceId}/operations/${op.name}/run`, { method: "POST", body: { arguments: parsed } });
      setResult(JSON.stringify(reply.result, null, 2));
    } catch (e) {
      setError(humanMessage(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title={`${t("try")}: ${op.title}`} actions={<Button variant="primary" busy={busy} onClick={run}>{t("run")}</Button>}>
      <div className="space-y-3">
        <Problem deviceId={deviceId} error={error} context={`${t("try")}: ${op.title} (${op.type})`} />
        {op.params.length > 0 && (
          <>
            <p className="text-xs text-muted">{op.params.map((p) => `${p.name}: ${p.type}`).join(", ")}</p>
            <TextArea mono rows={4} label={t("arguments")} value={args} onChange={setArgs} />
          </>
        )}
        {result !== null && <pre className="whitespace-pre-wrap break-all font-mono text-xs">{result}</pre>}
      </div>
    </Modal>
  );
}

function Skills({ device }) {
  const t = useTexts();
  const { Alert, Button, Card, Switch, TextField } = ui;
  const [items, setItems] = useState([]);
  const [query, setQuery] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState(null);
  const load = useCallback(async () => {
    setItems((await api(`/x/udm/skills?q=${encodeURIComponent(query)}`)).items);
  }, [query]);
  useEffect(() => {
    load().catch((e) => setError(humanMessage(e)));
  }, [load]);
  const run = async (action) => {
    setError(null);
    try {
      await action();
      await load();
    } catch (e) {
      setError(humanMessage(e));
    }
  };
  const serverId = device.mcp_server_id;
  return (
    <Card title={t("skills")} info={t("skills_info")}>
      {error && <Alert>{error}</Alert>}
      <TextField label={t("skill_search")} value={query} onCommit={setQuery} />
      {items.map((skill) => (
        <Switch
          key={skill.id}
          label={skill.name}
          checked={skill.mcp_servers.includes(serverId)}
          onChange={(attached) => void run(() => api(`/x/udm/devices/${device.id}/skills/${skill.id}`, { method: "PUT", body: { attached } }))}
        />
      ))}
      <div className="flex flex-wrap items-end gap-2">
        <TextField label={t("new_skill")} value={name} onCommit={setName} />
        <Button
          disabled={!name.trim()}
          onClick={() =>
            void run(async () => {
              await api(`/x/udm/devices/${device.id}/skills`, { method: "POST", body: { name: name.trim() } });
              setName("");
            })
          }
        >
          {t("create_skill")}
        </Button>
      </div>
    </Card>
  );
}

export function DevicePage() {
  const t = useTexts();
  const navigate = useNavigate();
  const { deviceId } = useParams();
  const { Alert, Button, Card, Modal, Page, Switch, TextArea, TextField } = ui;
  const [device, setDevice] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState("");
  const [hint, setHint] = useState("");
  const [proposal, setProposal] = useState(null);
  const [trying, setTrying] = useState(null);
  /** usunięcie czekające na potwierdzenie: co zniknie, skąd i czym to zrobić */
  const [pending, setPending] = useState(null);
  const base = `/x/udm/devices/${deviceId}`;

  const load = useCallback(async () => setDevice(await api(base)), [base]);
  useEffect(() => {
    load().catch((e) => setError(humanMessage(e)));
    const timer = setInterval(() => void load().catch(() => undefined), 20000);
    return () => clearInterval(timer);
  }, [load]);

  const run = async (key, action) => {
    setBusy(key);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(humanMessage(e));
    } finally {
      setBusy("");
    }
  };

  if (!device) return <Page title="UDM" crumbs={[{ label: "UDM", to: "/addons/udm" }]}>{error && <Alert>{error}</Alert>}</Page>;

  const change = (body) => run("change", async () => setDevice(await api(base, { method: "PATCH", body })));
  const save = (operations) =>
    run("save", async () => {
      setDevice(await api(`${base}/operations`, { method: "PUT", body: { operations } }));
      setProposal(null);
    });

  /** Przed każdą zmianą, która coś usuwa, pokazujemy, z których skilli zniknie. */
  const confirmRemoval = (names, action, triggers = []) =>
    run("usage", async () => {
      if (!names.length && !triggers.length) return action();
      const usage = await api(`${base}/usage`);
      const skills = usage.skills.filter((s) => !s.tools || s.tools.some((n) => names.includes(n)));
      setPending({ names, triggers, skills, agents: usage.agents, action });
    });

  const generate = () =>
    run("generate", async () => {
      const reply = await api(`${base}/generate`, { method: "POST", body: { hint } });
      const proposed = new Set(reply.operations.map((o) => o.name));
      const rows = [
        ...reply.operations.map((op) => ({ op, picked: op.permission === "read" })),
        ...device.operations.filter((o) => !proposed.has(o.name)).map((op) => ({ op, picked: false, gone: true })),
      ];
      setProposal({ rows, rejected: reply.rejected, advice: reply.advice });
    });

  const apply = () => {
    const operations = proposal.rows.filter((r) => r.picked).map((r) => r.op);
    const kept = new Set(operations.map((o) => o.name));
    return confirmRemoval(device.operations.map((o) => o.name).filter((n) => !kept.has(n)), () => save(operations));
  };

  const askForget = () =>
    run("usage", async () => {
      const { items } = await api(`${base}/triggers`);
      await confirmRemoval(device.operations.map((o) => o.name), () => run("forget", forget), items.map((i) => i.name));
    });

  const forget = async () => {
    await api(base, { method: "DELETE" });
    navigate("/addons/udm", { replace: true });
  };

  return (
    <Page
      title={device.name}
      crumbs={[{ label: "UDM", to: "/addons/udm" }]}
      actions={
        <Button variant="ghost" onClick={() => void askForget()}>
          <Trash2 size={14} aria-hidden />
          {t("forget")}
        </Button>
      }
    >
      {error && <Alert>{error}</Alert>}
      <Card title={t("device")}>
        <p className="text-sm">
          <Status online={device.online} /> · {t(`kind.${device.kind}`)}
        </p>
        <TextField label={t("name")} value={device.name} onCommit={(name) => name.trim() && void change({ name: name.trim() })} />
        <p className="break-all text-xs text-muted">
          {t("address")}: {device.address}
          {Object.entries(device.info).map(([k, v]) => ` · ${k}: ${Array.isArray(v) ? v.join(", ") : v}`)}
        </p>
        <Switch label={t("writes")} info={t("writes_info")} checked={device.allow_writes} onChange={(allow_writes) => void change({ allow_writes })} />
      </Card>

      <Card title={device.operations.length ? t("regenerate") : t("generate")}>
        <TextArea rows={3} label={t("hint")} value={hint} onChange={setHint} />
        <div>
          <Button variant="primary" busy={busy === "generate"} onClick={generate}>
            <Sparkles size={14} aria-hidden />
            {device.operations.length ? t("regenerate") : t("generate")}
          </Button>
        </div>
        {busy === "generate" && <p className="text-sm text-muted">{t("generating")}</p>}
      </Card>

      {proposal && (
        <Card title={t("proposal")}>
          <Advice text={proposal.advice} />
          {proposal.rejected.length > 0 && <p className="text-xs text-warning">{t("rejected", { list: proposal.rejected.join("; ") })}</p>}
          {proposal.rows.map((row, index) => (
            <label key={row.op.name} className="flex items-start gap-2">
              <input
                type="checkbox"
                className="mt-1"
                checked={row.picked}
                onChange={(e) => setProposal((p) => ({ ...p, rows: p.rows.map((r, i) => (i === index ? { ...r, picked: e.target.checked } : r)) }))}
              />
              <Details op={row.op} />
              {row.gone && <span className="text-xs text-warning">{t("gone")}</span>}
            </label>
          ))}
          <div className="flex gap-2">
            <Button variant="primary" busy={busy === "save"} onClick={apply}>
              {t("apply")}
            </Button>
            <Button variant="ghost" onClick={() => setProposal(null)}>
              {t("cancel")}
            </Button>
          </div>
        </Card>
      )}

      <Card title={t("operations")}>
        {!device.operations.length && <p className="text-sm text-muted">{t("no_operations")}</p>}
        {device.server && <p className="text-xs text-muted">{t("server", { name: device.server.name })}</p>}
        {device.server?.error && <Alert>{t("server_error", { error: device.server.error })}</Alert>}
        {device.operations.map((op) => (
          <div key={op.name} className="flex items-start gap-2">
            <Details op={op} />
            <Button variant="ghost" aria-label={`${t("try")}: ${op.title}`} onClick={() => setTrying(op)}>
              <Play size={14} aria-hidden />
            </Button>
            <Button variant="ghost" aria-label={t("delete_op", { name: op.title })} onClick={() => void confirmRemoval([op.name], () => save(device.operations.filter((o) => o.name !== op.name)))}>
              <Trash2 size={14} aria-hidden />
            </Button>
          </div>
        ))}
        {device.operations.length > 0 && (
          <div>
            <Button variant="ghost" onClick={() => void confirmRemoval(device.operations.map((o) => o.name), () => save([]))}>
              {t("delete_all")}
            </Button>
          </div>
        )}
      </Card>

      {device.mcp_server_id && <Skills key={device.mcp_server_id} device={device} />}

      <Triggers key={device.id} device={device} onConsent={(allow_keys) => void change({ allow_keys })} />

      {trying && <TryModal deviceId={deviceId} op={trying} onClose={() => setTrying(null)} />}

      {pending && (
        <Modal
          open
          onOpenChange={(o) => !o && setPending(null)}
          title={t("confirm_title")}
          actions={
            <Button
              variant="danger"
              onClick={() => {
                const { action } = pending;
                setPending(null);
                void run("remove", action);
              }}
            >
              {t("confirm")}
            </Button>
          }
        >
          <div className="space-y-2 text-sm">
            {pending.names.length > 0 && <p>{t("removed", { list: pending.names.join(", ") })}</p>}
            {pending.triggers.length > 0 && <p>{t("removed_triggers", { list: pending.triggers.join(", ") })}</p>}
            {pending.skills.length ? (
              <>
                <p>{t("from_skills")}</p>
                <ul className="list-disc pl-5">
                  {pending.skills.map((s) => (
                    <li key={s.id}>{s.name}</li>
                  ))}
                </ul>
                {pending.agents.length > 0 && <p className="text-muted">{t("agents", { list: pending.agents.map((a) => a.name).join(", ") })}</p>}
              </>
            ) : (
              <p className="text-muted">{t("no_usage")}</p>
            )}
          </div>
        </Modal>
      )}
    </Page>
  );
}

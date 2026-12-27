// SPDX-License-Identifier: Apache-2.0
import { api, humanMessage, t as hostText, ui, useLocale } from "@xbpm/sdk";
import { Play, Sparkles, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ArmSection } from "./arm";
import { EventsCard } from "./events";
import { Advice, Problem } from "./help";
import { Status } from "./list";
import { useTexts } from "./texts";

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
export function TryPage() {
  const t = useTexts();
  const { deviceId, opName } = useParams();
  const { Alert, Button, Card, Page, ProgressIndicator, TextArea } = ui;
  const [device, setDevice] = useState(null);
  const [args, setArgs] = useState(null);
  const [picture, setPicture] = useState(null);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api(`/x/udm/devices/${deviceId}`).then(setDevice, (e) => setError(humanMessage(e)));
  }, [deviceId]);
  const home = { label: "UDM", to: "/addons/udm" };
  const op = device?.operations.find((o) => o.name === opName);
  if (!op)
    return (
      <Page title={t("try")} crumbs={[home]}>
        {error ? <Alert>{error}</Alert> : device ? <Alert>{t("no_operations")}</Alert> : <ProgressIndicator active />}
      </Page>
    );
  const example = JSON.stringify(Object.fromEntries(op.params.filter((p) => p.required).map((p) => [p.name, p.enum ? p.enum[0] : p.type === "string" ? "" : p.name === "x" ? 120 : p.name === "y" ? 30 : p.name === "z" ? 60 : (p.minimum ?? 0)])));
  const text = args ?? example;
  const run = async () => {
    setError(null);
    setResult(null);
    setPicture(null);
    let parsed;
    try {
      parsed = JSON.parse(text || "{}");
    } catch {
      return setError(t("bad_json"));
    }
    setBusy(true);
    try {
      const reply = await api(`/x/udm/devices/${deviceId}/operations/${op.name}/run`, { method: "POST", body: { arguments: parsed } });
      const { _image, ...rest } = reply.result ?? {};
      if (_image) setPicture(`data:${_image[0]};base64,${_image[1]}`);
      setResult(JSON.stringify(_image ? rest : reply.result, null, 2));
    } catch (e) {
      setError(humanMessage(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Page
      title={`${t("try")}: ${op.title}`}
      crumbs={[home, { label: device.name, to: `/addons/udm/${deviceId}` }]}
      actions={
        <Button variant="primary" busy={busy} onClick={run}>
          {t("run")}
        </Button>
      }
    >
      <Card>
        <Details op={op} />
        {op.params.length > 0 && (
          <>
            <p className="text-xs text-muted">{op.params.map((p) => `${p.name}: ${p.type}`).join(", ")}</p>
            <TextArea mono rows={4} label={t("arguments")} value={text} onChange={setArgs} />
          </>
        )}
        <Problem deviceId={deviceId} error={error} context={`${t("try")}: ${op.title} (${op.type})`} />
        <ProgressIndicator active={busy} />
        {picture && <img src={picture} alt={t("arm.photo_alt")} className="w-full max-w-2xl rounded-md border border-border" />}
        {result !== null && <pre className="whitespace-pre-wrap break-all font-mono text-xs">{result}</pre>}
      </Card>
    </Page>
  );
}

/** Kto korzysta z serwera MCP urządzenia: lista powiązana jak w XBPM, tylko z odpięciem. */
function UsedBy({ serverId }) {
  const t = useTexts();
  const { Alert, ProgressIndicator, RelatedList } = ui;
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  const load = useCallback(async () => {
    const data = await api(`/agents/mcp-servers/${serverId}/usage`);
    setItems([
      ...(data.used_by_skills ?? []).map((s) => ({ ...s, type: "skills", kind: "skill", to: `/config/skills/${s.id}` })),
      // agenci przez skill znikają razem z odpięciem skilla, więc tu są tylko przypięci wprost
      ...data.used_by_agents.filter((a) => a.direct !== false).map((a) => ({ ...a, type: "agents", kind: "agent", to: `/agents/${a.id}` })),
    ]);
  }, [serverId]);
  useEffect(() => {
    load().catch((e) => setError(humanMessage(e)));
  }, [load]);
  const detach = async (item) => {
    setError(null);
    try {
      await api(`/${item.type}/${item.id}/links/mcp_servers/${serverId}`, { method: "DELETE" });
      await load();
    } catch (e) {
      setError(humanMessage(e));
    }
  };
  if (!items) return error ? <Alert>{error}</Alert> : <ProgressIndicator active />;
  return (
    <>
      {error && <Alert>{error}</Alert>}
      <RelatedList
        label={hostText("library.used_by_names")}
        collapseKey="udm.used_by"
        empty={t("used_by_empty")}
        items={items.map((item) => ({
          id: `${item.type}-${item.id}`,
          name: item.name,
          kind: hostText(`related.kind.${item.kind}`),
          to: item.to,
          onRemove: () => void detach(item),
          removeLabel: hostText("library.detach", { name: item.name }),
        }))}
      />
    </>
  );
}

export function DevicePage() {
  const t = useTexts();
  const navigate = useNavigate();
  const { deviceId } = useParams();
  const { Alert, Button, Card, LinkButton, Modal, Page, ProgressIndicator, Switch, TextArea, TextField } = ui;
  const [device, setDevice] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState("");
  const [hint, setHint] = useState("");
  const locale = useLocale();
  /** rośnie po zmianach, które mogą zmienić stan ramienia */
  const [version, setVersion] = useState(0);
  const [proposal, setProposal] = useState(null);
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

  if (!device) return <Page title="UDM" crumbs={[{ label: "UDM", to: "/addons/udm" }]}>{error ? <Alert>{error}</Alert> : <ProgressIndicator active step={t("loading_device")} />}</Page>;

  const change = (body) =>
    run("change", async () => {
      setDevice(await api(base, { method: "PATCH", body }));
      setVersion((v) => v + 1);
    });
  const save = (operations) =>
    run("save", async () => {
      setDevice(await api(`${base}/operations`, { method: "PUT", body: { operations } }));
      setProposal(null);
      setVersion((v) => v + 1);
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
      const reply = await api(`${base}/generate`, { method: "POST", body: { hint, lang: locale } });
      const proposed = new Set(reply.operations.map((o) => o.name));
      const rows = [
        // gotowy zestaw (ramię, kamera) jest zaznaczony w całości, propozycje AI tylko odczyty
        ...reply.operations.map((op) => ({ op, picked: Boolean(reply.builtin) || op.permission === "read" })),
        ...device.operations.filter((o) => !proposed.has(o.name)).map((op) => ({ op, picked: false, gone: true })),
      ];
      setProposal({ rows, rejected: reply.rejected, advice: reply.advice, builtin: reply.builtin });
      if (reply.builtin) setVersion((v) => v + 1);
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
      <Card title={t("device")} collapseKey="udm.device">
        <p className="text-sm">
          <Status online={device.online} /> · {t(`kind.${device.kind}`)}
        </p>
        <TextField label={t("name")} value={device.name} onCommit={(name) => name.trim() && void change({ name: name.trim() })} />
        <p className="break-all text-xs text-muted">
          {t("address")}: {device.address}
          {Object.entries(device.info).map(([k, v]) => ` · ${k}: ${Array.isArray(v) ? v.join(", ") : v}`)}
        </p>
        <Switch label={t("writes")} info={t("writes_info")} checked={device.allow_writes} onChange={(allow_writes) => void change({ allow_writes })} />
        {device.kind === "input" && device.info.input === "keyboard" && <Switch label={t("allow_keys")} info={t("allow_keys_info")} checked={Boolean(device.allow_keys)} onChange={(allow_keys) => void change({ allow_keys })} />}
      </Card>

      <Card title={device.operations.length ? t("regenerate") : t("generate")} collapseKey="udm.generate">
        <TextArea rows={3} label={t("hint")} value={hint} onChange={setHint} />
        <div>
          <Button variant="primary" busy={busy === "generate"} onClick={generate}>
            <Sparkles size={14} aria-hidden />
            {device.operations.length ? t("regenerate") : t("generate")}
          </Button>
        </div>
        <ProgressIndicator active={busy === "generate"} step={t("generating")} />
        {proposal && (
          <section aria-label={t("proposal")} className="space-y-3 rounded-md border border-border p-3">
            <p className="text-sm font-medium">{proposal.builtin ? t("arm.ready_ops") : t("proposal")}</p>
          {proposal.builtin ? <p role="status" className="text-sm">{proposal.advice}</p> : <Advice text={proposal.advice} />}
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
            <Button onClick={() => setProposal(null)}>{t("cancel")}</Button>
          </div>
          </section>
        )}
      </Card>

      <ArmSection deviceId={device.id} version={version} />

      <Card title={t("operations")} collapseKey="udm.operations">
        {!device.operations.length && <p className="text-sm text-muted">{t("no_operations")}</p>}
        {device.server && <p className="text-xs text-muted">{t("server", { name: device.server.name })}</p>}
        {device.server?.error && <Alert>{t("server_error", { error: device.server.error })}</Alert>}
        {device.operations.map((op) => (
          <div key={op.name} className="flex items-start gap-2">
            <Details op={op} />
            <LinkButton variant="ghost" aria-label={`${t("try")}: ${op.title}`} to={`/addons/udm/${deviceId}/try/${op.name}`}>
              <Play size={14} aria-hidden />
            </LinkButton>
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

      {device.mcp_server_id && <UsedBy key={device.mcp_server_id} serverId={device.mcp_server_id} />}

      {/* klucz z operacjami: nowy odczyt od razu jest na liście */}
      {device.kind !== "sim" && <EventsCard key={`${device.id}:${device.operations.map((o) => o.name).join()}`} deviceId={device.id} />}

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

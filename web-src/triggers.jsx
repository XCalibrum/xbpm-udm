// SPDX-License-Identifier: Apache-2.0
/** Wyzwalacze urządzenia: nasłuch na żywo, propozycje AI z odebranych komunikatów i zapis usługi wyzwalającej XBPM. */
import { api, humanMessage, ui } from "@xbpm/sdk";
import { Ear, Pencil, Plus, Send, Sparkles, Square, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Advice, Missing, Problem } from "./help";
import { useTexts } from "./texts";

const STATE_TONE = { connected: "text-success", connecting: "text-warning", stopped: "text-muted", error: "text-danger" };
const OPERATORS = ["eq", "ne", "gt", "ge", "lt", "le", "contains", "exists"];
const POLLED = ["http.request", "tcp.exchange", "serial.exchange", "ipp.status", "ipp.jobs", "printer.status", "printer.jobs"];
const LISTEN_MS = 1000;
const KEEP = 100;

const defaults = (source) => Object.fromEntries((source?.fields ?? []).filter((f) => f.default !== null).map((f) => [f.name, f.default]));
const slug = (text) =>
  text
    .toLowerCase()
    .replace(/ł/g, "l")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
/** Liczba i true/false z pola tekstowego zostają liczbą i wartością logiczną. */
const typed = (text) => (text === "true" ? true : text === "false" ? false : text.trim() !== "" && !Number.isNaN(Number(text)) ? Number(text) : text);

function SourceFields({ device, source, config, onChange }) {
  const t = useTexts();
  const { InputField, Segmented, Switch, ChoiceList } = ui;
  const set = (name, value) => onChange({ ...config, [name]: value });
  return source.fields.map((field) => {
    const label = t(`field.${field.name}`);
    const value = config[field.name];
    if (field.type === "choice")
      return <Segmented key={field.name} label={label} value={String(value)} onChange={(v) => set(field.name, field.options.find((o) => String(o) === v))} options={field.options.map((o) => ({ value: String(o), label: String(o) }))} />;
    if (field.type === "multi")
      return (
        <div key={field.name} className="flex flex-wrap gap-4">
          {field.options.map((o) => (
            <Switch key={o} label={t(`mouse.${o}`)} checked={(value ?? []).includes(o)} onChange={(on) => set(field.name, on ? [...(value ?? []), o] : value.filter((v) => v !== o))} />
          ))}
        </div>
      );
    if (field.type === "operation") {
      const reads = device.operations.filter((o) => POLLED.includes(o.type) && o.permission === "read" && !o.params.length);
      const current = reads.find((o) => JSON.stringify({ type: o.type, config: o.config }) === JSON.stringify(value));
      return reads.length ? (
        <div key={field.name} className="space-y-1">
          <p className="text-sm text-muted">{label}</p>
          <ChoiceList label={label} value={current?.name ?? null} choices={reads.map((o) => ({ value: o.name, label: o.title }))} onChange={(name) => { const op = reads.find((o) => o.name === name); set(field.name, { type: op.type, config: op.config }); }} />
        </div>
      ) : (
        <p key={field.name} className="text-sm text-muted">{t("no_reads")}</p>
      );
    }
    const number = field.type !== "text";
    return <InputField key={field.name} label={label} type={number ? "number" : "text"} step={field.type === "number" ? "any" : undefined} value={String(value ?? "")} onChange={(v) => set(field.name, number && v !== "" ? Number(v) : v)} />;
  });
}

/** Zmiana wyzwalacza z podglądem: ile odebranych komunikatów pasuje i co dostanie proces. */
function Editor({ base, draft, setDraft, messages, busy, onSave, onCancel }) {
  const t = useTexts();
  const { Alert, Button, Card, InputField, Segmented, Switch } = ui;
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const trigger = draft.trigger;
  const set = (change) => setDraft({ ...draft, trigger: { ...trigger, ...change } });
  const setCondition = (index, change) => set({ conditions: trigger.conditions.map((c, i) => (i === index ? { ...c, ...change } : c)) });
  const body = JSON.stringify({ trigger, messages: messages.map((m) => m.message) });
  const ready = Boolean(trigger.name.trim() && trigger.event_name.trim());
  useEffect(() => {
    if (!ready) return undefined;
    let current = true;
    const timer = setTimeout(() => {
      api(`${base}/triggers/check`, { method: "POST", body: JSON.parse(body) }).then(
        (r) => current && (setResult(r), setError(null)),
        (e) => current && (setResult(null), setError(humanMessage(e))),
      );
    }, 400);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [base, body, ready]);
  const sample = result?.sample ?? draft.sample ?? null;
  return (
    <Card title={draft.id ? t("trigger_edit") : t("trigger_new")} initialCollapsed={false}>
      <InputField label={t("name")} required value={trigger.name} onChange={(name) => set(draft.id || trigger.event_name !== slug(trigger.name) ? { name } : { name, event_name: slug(name) })} />
      <InputField label={t("event_name")} required value={trigger.event_name} onChange={(event_name) => set({ event_name })} />
      <p className="text-xs text-muted">
        {t("source")}: {t(`source.${trigger.source.type}`)}
      </p>
      {["serial.lines", "tcp.lines"].includes(trigger.source.type) && (
        <>
          <InputField label={t("template")} placeholder="T:{temp} H:{hum}" value={trigger.template} onChange={(template) => set({ template })} />
          <p className="text-xs text-muted">{t("template_info")}</p>
        </>
      )}
      <p className="text-sm font-medium">{t("conditions")}</p>
      {!trigger.conditions.length && <p className="text-xs text-muted">{t("no_conditions")}</p>}
      {trigger.conditions.map((c, index) => (
        <div key={index} className="flex flex-wrap items-end gap-2">
          <InputField label={t("field")} value={c.field} onChange={(field) => setCondition(index, { field })} />
          <Segmented label={t("operator")} value={c.op} onChange={(op) => setCondition(index, { op })} options={OPERATORS.map((o) => ({ value: o, label: t(`op.${o}`) }))} />
          {c.op !== "exists" && <InputField label={t("value")} value={c.text ?? String(c.value ?? "")} onChange={(text) => setCondition(index, { text, value: typed(text) })} />}
          <Button variant="ghost" aria-label={t("condition_remove")} onClick={() => set({ conditions: trigger.conditions.filter((_, i) => i !== index) })}>
            <X size={14} aria-hidden />
          </Button>
        </div>
      ))}
      <div>
        <Button variant="ghost" onClick={() => set({ conditions: [...trigger.conditions, { field: "", op: "eq", value: "" }] })}>
          <Plus size={14} aria-hidden />
          {t("condition_add")}
        </Button>
      </div>
      {trigger.conditions.length > 0 && <Switch label={t("once")} info={t("once_info")} checked={trigger.once} onChange={(once) => set({ once })} />}
      <InputField label={t("cooldown")} type="number" min={0} value={String(trigger.cooldown_s)} onChange={(v) => set({ cooldown_s: Number(v) || 0 })} />
      {error && <Alert>{error}</Alert>}
      {messages.length > 0 && result && (
        <p role="status" className={`text-sm ${result.matches.length ? "text-success" : "text-warning"}`}>
          {t("matches", { count: result.matches.length, total: messages.length })}
        </p>
      )}
      {sample && (
        <>
          <p className="text-xs text-muted">{t("payload")}</p>
          <pre className="whitespace-pre-wrap break-all rounded-md bg-raised p-2 font-mono text-xs">{JSON.stringify(sample, null, 2)}</pre>
        </>
      )}
      <div className="flex gap-2">
        <Button variant="primary" busy={busy} disabled={!ready || Boolean(error)} onClick={() => onSave(draft, sample)}>
          {t("save")}
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          {t("cancel")}
        </Button>
      </div>
    </Card>
  );
}

export function Triggers({ device, onConsent }) {
  const t = useTexts();
  const { Button, Card, LinkButton, ProgressIndicator, Segmented, Switch, TextArea } = ui;
  const base = `/x/udm/devices/${device.id}`;
  const [info, setInfo] = useState(null);
  const [type, setType] = useState("");
  const [config, setConfig] = useState({});
  /** trwający nasłuch: `{id, ready}` */
  const [live, setLive] = useState(null);
  const [messages, setMessages] = useState([]);
  /** źródło, z którego pochodzą pokazane komunikaty (pola formularza mogły się już zmienić) */
  const [heard, setHeard] = useState(null);
  const [hint, setHint] = useState("");
  const [proposal, setProposal] = useState(null);
  const [draft, setDraftState] = useState(null);
  // edytor ma własny adres (`?trigger=`), więc „Wstecz” go zamyka
  const [params, setParams] = useSearchParams();
  const editing = params.get("trigger");
  const setDraft = (next) => {
    setDraftState(next);
    const key = next ? (next.id ?? "new") : null;
    if (key !== editing) setParams(key ? { trigger: key } : {}, { replace: Boolean(editing) });
  };
  const [saved, setSaved] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState(null);
  /** nasłuch ruszy sam, gdy doinstaluje się brakujący program */
  const [installing, setInstalling] = useState(false);

  const load = useCallback(async () => {
    const data = await api(`${base}/triggers`);
    setInfo(data);
    return data;
  }, [base]);
  useEffect(() => {
    load().then(
      (data) => {
        setType(data.sources[0].type);
        setConfig(defaults(data.sources[0]));
      },
      (e) => setError(humanMessage(e)),
    );
    const timer = setInterval(() => void load().catch(() => undefined), 5000);
    return () => clearInterval(timer);
  }, [load]);

  const liveKey = live?.id;
  useEffect(() => {
    if (!liveKey) return undefined;
    let current = true;
    let after = 0;
    let timer = null;
    const poll = async () => {
      try {
        const r = await api(`${base}/listen/${liveKey}?after=${after}`);
        if (!current) return;
        if (r.messages.length) {
          after = r.messages[r.messages.length - 1].n;
          setMessages((old) => [...old, ...r.messages].slice(-KEEP));
        }
        if (r.error) {
          setError(r.error);
          setLive(null);
          return;
        }
        setLive((l) => (l && l.id === liveKey && l.ready !== r.ready ? { ...l, ready: r.ready } : l));
      } catch (e) {
        if (!current) return;
        setError(humanMessage(e));
        setLive(null);
        return;
      }
      timer = setTimeout(poll, LISTEN_MS);
    };
    void poll();
    return () => {
      current = false;
      clearTimeout(timer);
      api(`${base}/listen/${liveKey}`, { method: "DELETE" }).catch(() => undefined);
    };
  }, [base, liveKey]);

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

  const problem = <Problem deviceId={device.id} error={error} context={type && `${t("triggers")}: ${t(`source.${type}`)}`} />;
  const missing = info?.sources.find((s) => s.type === type)?.missing ?? [];
  const waiting = missing.some((m) => m.busy);
  const startRef = useRef(null);
  useEffect(() => {
    if (!installing || waiting) return;
    setInstalling(false);
    if (!missing.length) void startRef.current?.();
  }, [installing, waiting, missing.length]);
  if (!info) return error ? problem : <ProgressIndicator active />;
  // po odświeżeniu strony zapisany wyzwalacz otwiera się z adresu
  const stored = info.items?.find((i) => i.id === editing);
  const open = editing ? (draft && (draft.id ?? "new") === editing ? draft : stored && { id: stored.id, trigger: stored.trigger, sample: null }) : null;
  if (!info.available)
    return (
      <Card title={t("triggers")} collapseKey="udm.triggers">
        <p className="text-sm text-muted">{t("triggers_old_host")}</p>
      </Card>
    );
  const source = info.sources.find((s) => s.type === type);
  const keyboard = device.kind === "input" && device.info.input === "keyboard";
  const blocked = (type.startsWith("input.") && keyboard && !device.allow_keys) || missing.some((m) => !m.can_install);

  const listen = () =>
    run("listen", async () => {
      const wanted = { type, config };
      const { id } = await api(`${base}/listen`, { method: "POST", body: { source: wanted } });
      setMessages([]);
      setHeard(wanted);
      setSaved(null);
      setLive({ id, ready: false });
    });
  startRef.current = listen;
  const start = () =>
    missing.length
      ? run("listen", async () => {
          for (const { name } of missing) await api(`/x/udm/helpers/${name}/install`, { method: "POST" });
          await load();
          setInstalling(true);
        })
      : listen();
  const propose = () =>
    run("propose", async () => {
      const body = { hint, source: messages.length ? heard : null, messages: messages.map((m) => m.message) };
      setProposal(await api(`${base}/triggers/propose`, { method: "POST", body }));
    });
  const fromMessage = (message) => {
    const simple = Object.entries(message).filter(([k, v]) => k !== "text" && k !== "hex" && typeof v !== "object");
    // przycisk ma stałe wartości, więc od razu są warunkiem, a kod z czytnika jest za każdym razem inny
    const conditions = heard.type === "input.button" || heard.type === "input.key" || heard.type === "device.presence" ? simple.filter(([k]) => k !== "code").map(([field, value]) => ({ field, op: "eq", value })) : [];
    setDraft({ trigger: { name: "", description: "", event_name: "", source: heard, template: "", conditions, once: false, cooldown_s: 0 }, sample: null });
  };
  const save = (item, sample) =>
    run("save", async () => {
      const conditions = item.trigger.conditions.map(({ field, op, value }) => ({ field, op, value }));
      const path = item.id ? `${base}/triggers/${item.id}` : `${base}/triggers`;
      const { id } = await api(path, { method: item.id ? "PUT" : "POST", body: { trigger: { ...item.trigger, conditions }, sample } });
      setSaved({ id, event: item.trigger.event_name });
      setDraft(null);
      setProposal((p) => p && { ...p, triggers: p.triggers.filter((x) => x.trigger !== item.origin) });
      await load();
    });
  const summary = (trigger) => (
    <p className="break-all font-mono text-xs text-muted">
      {t(`source.${trigger.source.type}`)}
      {trigger.template ? ` · ${trigger.template}` : ""}
      {trigger.conditions.map((c) => ` · ${c.field} ${t(`op.${c.op}`)} ${c.op === "exists" ? "" : c.value}`)}
      {trigger.once ? ` · ${t("once")}` : ""}
      {trigger.cooldown_s ? ` · ${t("cooldown")}: ${trigger.cooldown_s}` : ""}
    </p>
  );

  return (
    <>
      <Card title={t("triggers")} info={t("triggers_info")} collapseKey="udm.triggers">
        {problem}
        {saved && (
          <p role="status" className="text-sm text-success">
            {t("trigger_saved", { event: saved.event })}{" "}
            <Link to={`/config/triggers/${saved.id}`} className="link">
              {t("trigger_open")}
            </Link>
          </p>
        )}
        {info.items.map((item) => {
          const state = item.listener?.state ?? "stopped";
          return (
            <div key={item.id} className="flex flex-wrap items-start gap-2">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">
                  <Link to={`/config/triggers/${item.id}`} className="link">
                    {item.name}
                  </Link>{" "}
                  <span className={`text-xs ${STATE_TONE[state]}`}>{t(`state.${state}`)}</span>
                </p>
                <p className="text-xs text-muted">
                  {t("event_name")}: {item.event_name}
                </p>
                {summary(item.trigger)}
                <Problem deviceId={device.id} error={item.listener?.error} context={`${t("triggers")}: ${t(`source.${item.trigger.source.type}`)}`} />
              </div>
              <Button variant="ghost" onClick={() => void run("toggle", async () => { await api(`/trigger-services/${item.id}/${item.enabled ? "stop" : "start"}`, { method: "POST" }); await load(); })}>
                {t(item.enabled ? "stop" : "start")}
              </Button>
              <LinkButton to={`/config/triggers/${item.id}/test`} variant="ghost" aria-label={`${t("trigger_test")}: ${item.name}`}>
                <Send size={14} aria-hidden />
              </LinkButton>
              <Button variant="ghost" aria-label={`${t("trigger_edit")}: ${item.name}`} onClick={() => setDraft({ id: item.id, trigger: item.trigger, sample: null })}>
                <Pencil size={14} aria-hidden />
              </Button>
              <Button variant="ghost" aria-label={`${t("trigger_delete")}: ${item.name}`} onClick={() => window.confirm(t("trigger_delete_confirm", { name: item.name })) && void run("delete", async () => { await api(`${base}/triggers/${item.id}`, { method: "DELETE" }); await load(); })}>
                <Trash2 size={14} aria-hidden />
              </Button>
            </div>
          );
        })}
        {info.sources.length > 1 && (
          <Segmented
            label={t("source")}
            value={type}
            onChange={(next) => {
              setInstalling(false);
              setType(next);
              setConfig(defaults(info.sources.find((s) => s.type === next)));
            }}
            options={info.sources.map((s) => ({ value: s.type, label: t(`source.${s.type}`) }))}
          />
        )}
        <p className="text-xs text-muted">{t(`source_info.${type}`)}</p>
        {keyboard && <Switch label={t("allow_keys")} info={t("allow_keys_info")} checked={Boolean(device.allow_keys)} onChange={onConsent} />}
        {source && <SourceFields key={type} device={device} source={source} config={config} onChange={setConfig} />}
        <Missing items={source?.missing} />
        <div className="flex flex-wrap items-center gap-2">
          {live ? (
            <Button onClick={() => setLive(null)}>
              <Square size={14} aria-hidden />
              {t("listen_stop")}
            </Button>
          ) : (
            <Button variant="primary" busy={busy === "listen" || installing} disabled={blocked} onClick={start}>
              <Ear size={14} aria-hidden />
              {missing.length && !blocked ? t("helper_install", { name: missing.map((m) => m.name).join(", ") }) : t("listen")}
            </Button>
          )}
          {live && (
            <span role="status" className={`text-sm ${live.ready ? "text-success" : "text-warning"}`}>
              {t(live.ready ? `listening.${heard?.type.startsWith("input.") ? "input" : "other"}` : "listen_starting")}
            </span>
          )}
        </div>
        {messages.length > 0 && (
          <ul aria-label={t("messages")} className="max-h-80 divide-y divide-border overflow-y-auto rounded-lg border border-border">
            {[...messages].reverse().map((m) => (
              <li key={m.n} className="flex items-start gap-2 px-3 py-1.5">
                <span className="shrink-0 text-xs text-muted">{m.time}</span>
                <code className="min-w-0 flex-1 break-all font-mono text-xs">{JSON.stringify(m.message)}</code>
                <Button variant="ghost" onClick={() => fromMessage(m.message)}>
                  {t("use_message")}
                </Button>
              </li>
            ))}
          </ul>
        )}
        <TextArea rows={2} label={t("trigger_hint")} value={hint} onChange={setHint} />
        <div>
          <Button busy={busy === "propose"} onClick={propose}>
            <Sparkles size={14} aria-hidden />
            {t("propose")}
          </Button>
        </div>
        <ProgressIndicator active={busy === "propose"} step={t("proposing")} />
      </Card>

      {proposal && (
        <Card title={t("proposal")} initialCollapsed={false}>
          {proposal.rejected.length > 0 && <p className="text-xs text-warning">{t("rejected", { list: proposal.rejected.join("; ") })}</p>}
          <Advice text={proposal.advice} />
          {!proposal.triggers.length && <p className="text-sm text-muted">{t("no_proposals")}</p>}
          {proposal.triggers.map((p) => (
            <div key={p.trigger.name + p.trigger.event_name} className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">
                  {p.trigger.name} <span className="font-mono text-xs text-muted">{p.trigger.event_name}</span>
                </p>
                <p className="text-xs text-muted">{p.trigger.description}</p>
                {summary(p.trigger)}
                {messages.length > 0 && <p className="text-xs text-muted">{t("matches", { count: p.matches.length, total: messages.length })}</p>}
              </div>
              <Button onClick={() => setDraft({ trigger: p.trigger, origin: p.trigger, sample: p.sample })}>{t("review")}</Button>
            </div>
          ))}
          <div>
            <Button variant="ghost" onClick={() => setProposal(null)}>
              {t("cancel")}
            </Button>
          </div>
        </Card>
      )}

      {open && <Editor key={open.id ?? "new"} base={base} draft={open} setDraft={setDraft} messages={messages} busy={busy === "save"} onSave={save} onCancel={() => setDraft(null)} />}
    </>
  );
}

// SPDX-License-Identifier: Apache-2.0
/**
 * `TriggerForm`: część formularza usługi wyzwalającej XBPM (rodzaj „Urządzenie”). Wybór urządzenia i tego, na co
 * nasłuchiwać. Nazwę, zdarzenie i zapis daje platforma, a `onChange` mówi jej, co wysłać do dodatku.
 */
import { api, humanMessage, ui } from "@xbpm/sdk";
import { Ear, Plus, Square, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useEvents } from "./events";
import { Missing, Problem } from "./help";
import { useTexts } from "./texts";

const OPERATORS = ["eq", "ne", "gt", "ge", "lt", "le", "contains", "exists"];
const LINE_SOURCES = ["serial.lines", "tcp.lines"];
const LISTEN_MS = 1000;
const KEEP = 100;

const DEVICES = { path: "/x/udm/device-options", toItem: (d) => ({ id: d.id, label: d.name, detail: d.address }) };

/** Liczba i true/false z pola tekstowego zostają liczbą i wartością logiczną. */
const typed = (text) => (text === "true" ? true : text === "false" ? false : text.trim() !== "" && !Number.isNaN(Number(text)) ? Number(text) : text);
const defaults = (event) => Object.fromEntries((event?.fields ?? []).filter((f) => f.default !== null).map((f) => [f.name, f.default]));
/** To samo zdarzenie: ten sam rodzaj źródła, a dla śledzonego odczytu ten sam odczyt. */
const sorted = (value) => (value && typeof value === "object" && !Array.isArray(value) ? Object.fromEntries(Object.keys(value).sort().map((k) => [k, sorted(value[k])])) : value);
const keyOf = (source) => JSON.stringify([source.type, sorted(source.config.request ?? null)]);

function Fields({ event, config, onChange }) {
  const t = useTexts();
  const { InputField, Segmented, Switch } = ui;
  const set = (name, value) => onChange({ ...config, [name]: value });
  return event.fields.map((field) => {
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
    const number = field.type !== "text";
    return <InputField key={field.name} label={label} type={number ? "number" : "text"} step={field.type === "number" ? "any" : undefined} value={String(value ?? "")} onChange={(v) => set(field.name, number && v !== "" ? Number(v) : v)} />;
  });
}

export function TriggerForm({ serviceId, onChange }) {
  const t = useTexts();
  const { Alert, Button, Card, ChoiceList, InputField, PickerChoiceField, ProgressIndicator, Segmented, Switch } = ui;
  const [deviceId, setDeviceId] = useState(null);
  const [device, setDevice] = useState(null);
  const [eventId, setEventId] = useState(null);
  const [config, setConfig] = useState({});
  const [template, setTemplate] = useState("");
  const [conditions, setConditions] = useState([]);
  const [once, setOnce] = useState(false);
  const [cooldown, setCooldown] = useState(0);
  /** zapisany wyzwalacz przy zmianie usługi, do czasu aż wczytają się zdarzenia jego urządzenia */
  const [stored, setStored] = useState(null);
  const [live, setLive] = useState(null);
  const [messages, setMessages] = useState([]);
  const [checked, setChecked] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [presetId, setPresetId] = useState(null);
  /** nazwa i zdarzenie z wybranej propozycji, platforma wpisuje je w puste pola */
  const [suggested, setSuggested] = useState(null);
  /** nasłuch ruszy sam, gdy doinstaluje się brakujący program */
  const [installing, setInstalling] = useState(false);
  const base = deviceId && `/x/udm/devices/${deviceId}`;
  const events = useEvents(deviceId);

  useEffect(() => {
    if (!serviceId) return;
    api(`/x/udm/trigger-services/${serviceId}`).then(
      (r) => {
        setStored(r);
        setDeviceId(r.device_id);
      },
      (e) => setError(humanMessage(e)),
    );
  }, [serviceId]);

  useEffect(() => {
    setDevice(null);
    if (!deviceId) return;
    let current = true;
    api(`/x/udm/devices/${deviceId}`).then(
      (d) => current && setDevice(d),
      (e) => current && setError(humanMessage(e)),
    );
    return () => void (current = false);
  }, [deviceId]);

  const saved = stored && stored.device_id === deviceId ? stored.trigger : null;
  const listed = events.items;
  // odczyt usuniętej operacji nie jest już na liście, ale zapisana usługa nadal z niego korzysta
  const items =
    listed && saved && !listed.some((e) => keyOf(e.source) === keyOf(saved.source))
      ? [{ id: "saved", title: null, command: saved.source.config.request?.type ?? "", source: saved.source, fields: [], missing: [] }, ...listed]
      : listed;
  const event = items?.find((e) => e.id === eventId) ?? null;

  const filled = useRef(false);
  useEffect(() => {
    if (!saved || !items || filled.current) return;
    filled.current = true;
    const found = items.find((e) => keyOf(e.source) === keyOf(saved.source));
    setEventId(found.id);
    const { request: _, ...own } = saved.source.config;
    setConfig({ ...defaults(found), ...own });
    setTemplate(saved.template);
    setConditions(saved.conditions);
    setOnce(saved.once);
    setCooldown(saved.cooldown_s);
  }, [saved, items]);

  const reset = () => {
    setLive(null);
    setMessages([]);
    setChecked(null);
    setInstalling(false);
    setError(null);
    setSuggested(null);
    setPresetId(null);
  };
  const pickDevice = (id) => {
    if (id === deviceId) return;
    reset();
    setEventId(null);
    setTemplate("");
    setConditions([]);
    setOnce(false);
    setDeviceId(id);
  };
  const pickEvent = (id) => {
    reset();
    setEventId(id);
    setTemplate("");
    setConditions([]);
    setOnce(false);
    setConfig(defaults(items.find((e) => e.id === id)));
  };

  const source = event && { type: event.source.type, config: { ...event.source.config, ...config } };
  const lines = source && LINE_SOURCES.includes(source.type);
  const trigger = source && {
    source,
    template: lines ? template : "",
    conditions: conditions.map(({ field, op, value }) => ({ field, op, value })),
    once: once && conditions.length > 0,
    cooldown_s: cooldown,
  };
  const use = ({ trigger: chosen }) => {
    const found = items.find((e) => keyOf(e.source) === keyOf(chosen.source));
    if (!found) return;
    if (found.id !== eventId) reset();
    const { request: _, ...own } = chosen.source.config;
    setEventId(found.id);
    setConfig({ ...defaults(found), ...own });
    setTemplate(chosen.template);
    setConditions(chosen.conditions);
    setOnce(chosen.once);
    setCooldown(chosen.cooldown_s);
    setSuggested({ name: chosen.name, event_name: chosen.event_name });
  };
  const choose = (id) => {
    const preset = events.presets.find((p) => p.id === id);
    if (!preset) return pickEvent(id);
    use(preset);
    setPresetId(id);
  };

  const sample = checked?.sample ?? null;
  const draft = JSON.stringify(trigger && { url: "/x/udm/trigger-services", body: { device_id: deviceId, trigger, sample }, suggested });
  useEffect(() => onChange(JSON.parse(draft)), [draft, onChange]);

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

  const check = messages.length && trigger ? JSON.stringify({ trigger: { ...trigger, name: "x", event_name: "x" }, messages: messages.map((m) => m.message) }) : "";
  useEffect(() => {
    if (!check) return undefined;
    let current = true;
    const timer = setTimeout(() => {
      api(`${base}/triggers/check`, { method: "POST", body: JSON.parse(check) }).then(
        (r) => current && (setChecked(r), setError(null)),
        (e) => current && (setChecked(null), setError(humanMessage(e))),
      );
    }, 400);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [base, check]);

  const run = async (action) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(humanMessage(e));
    } finally {
      setBusy(false);
    }
  };
  const missing = event?.missing ?? [];
  const waiting = missing.some((m) => m.busy);
  const keyboard = device?.kind === "input" && device.info.input === "keyboard";
  const blocked = (source?.type.startsWith("input.") && keyboard && !device.allow_keys) || missing.some((m) => !m.can_install);
  const listen = () =>
    run(async () => {
      const { id } = await api(`${base}/listen`, { method: "POST", body: { source } });
      setMessages([]);
      setChecked(null);
      setLive({ id, ready: false });
    });
  const startRef = useRef(null);
  startRef.current = listen;
  useEffect(() => {
    if (!installing || waiting) return;
    setInstalling(false);
    if (!missing.length) void startRef.current();
  }, [installing, waiting, missing.length]);
  const reload = events.reload;
  // instalacja trwa w tle: lista zdarzeń mówi, kiedy program jest już na miejscu
  useEffect(() => {
    if (!installing && !waiting) return undefined;
    const timer = setInterval(() => void reload(), 3000);
    return () => clearInterval(timer);
  }, [installing, waiting, reload]);
  const start = () =>
    missing.length
      ? run(async () => {
          for (const { name } of missing) await api(`/x/udm/helpers/${name}/install`, { method: "POST" });
          await reload();
          setInstalling(true);
        })
      : listen();
  const consent = useCallback(
    (allow_keys) =>
      api(`/x/udm/devices/${deviceId}`, { method: "PATCH", body: { allow_keys } }).then(setDevice, (e) => setError(humanMessage(e))),
    [deviceId],
  );
  const setCondition = (index, change) => setConditions(conditions.map((c, i) => (i === index ? { ...c, ...change } : c)));
  const label = (e) => e.title ?? (e.source.type === "poll.change" ? e.command : t(`source.${e.source.type}`));
  const problem = <Problem deviceId={deviceId} error={error ?? events.error} context={source ? `${t("triggers")}: ${t(`source.${source.type}`)}` : t("triggers")} />;

  return (
    <div className="space-y-4">
      <Card title={t("device")} collapseKey="udm.trigger.device">
        <PickerChoiceField label={t("device")} labelHidden source={DEVICES} value={deviceId} currentLabel={device?.name} onChange={pickDevice} empty={<p className="text-sm text-muted">{t("none")}</p>} />
        {!deviceId && problem}
      </Card>

      {deviceId && (
        <Card title={t("triggers")} collapseKey="udm.trigger.event">
          {problem}
          <ProgressIndicator active={!items && !events.error} />
          {items && <ChoiceList label={t("listen_on")} value={presetId ?? eventId} onChange={choose} choices={[...events.presets.map((p) => ({ value: p.id, label: p.trigger.name, detail: p.trigger.description || undefined })), ...items.map((e) => ({ value: e.id, label: label(e), detail: e.command || undefined }))]} />}
          {event && (
            <>
              <p className="text-xs text-muted">{t(`source_info.${source.type}`)}</p>
              <Fields event={event} config={config} onChange={setConfig} />
              <Missing items={missing} />
              {keyboard && source.type.startsWith("input.") && <Switch label={t("allow_keys")} info={t("allow_keys_info")} checked={Boolean(device.allow_keys)} onChange={consent} />}
            </>
          )}
        </Card>
      )}

      {event && (
        <Card title={t("conditions")} collapseKey="udm.trigger.conditions">
          {lines && (
            <>
              <InputField label={t("template")} placeholder="T:{temp} H:{hum}" value={template} onChange={setTemplate} />
              <p className="text-xs text-muted">{t("template_info")}</p>
            </>
          )}
          {!conditions.length && <p className="text-xs text-muted">{t("no_conditions")}</p>}
          {conditions.map((c, index) => (
            <div key={index} className="flex flex-wrap items-end gap-2">
              <InputField label={t("field")} value={c.field} onChange={(field) => setCondition(index, { field })} />
              <Segmented label={t("operator")} value={c.op} onChange={(op) => setCondition(index, { op })} options={OPERATORS.map((o) => ({ value: o, label: t(`op.${o}`) }))} />
              {c.op !== "exists" && <InputField label={t("value")} value={c.text ?? String(c.value ?? "")} onChange={(text) => setCondition(index, { text, value: typed(text) })} />}
              <Button variant="ghost" aria-label={t("condition_remove")} onClick={() => setConditions(conditions.filter((_, i) => i !== index))}>
                <X size={14} aria-hidden />
              </Button>
            </div>
          ))}
          <div>
            <Button variant="ghost" onClick={() => setConditions([...conditions, { field: "", op: "eq", value: "" }])}>
              <Plus size={14} aria-hidden />
              {t("condition_add")}
            </Button>
          </div>
          {conditions.length > 0 && <Switch label={t("once")} info={t("once_info")} checked={once} onChange={setOnce} />}
          <InputField label={t("cooldown")} type="number" min={0} value={String(cooldown)} onChange={(v) => setCooldown(Number(v) || 0)} />
        </Card>
      )}

      {event && (
        <Card title={t("preview")} info={t("preview_info")} collapseKey="udm.trigger.preview">
          <div className="flex flex-wrap items-center gap-2">
            {live ? (
              <Button onClick={() => setLive(null)}>
                <Square size={14} aria-hidden />
                {t("listen_stop")}
              </Button>
            ) : (
              <Button busy={busy || installing} disabled={blocked} onClick={start}>
                <Ear size={14} aria-hidden />
                {missing.length && !blocked ? t("helper_install", { name: missing.map((m) => m.name).join(", ") }) : t("listen")}
              </Button>
            )}
            {live && (
              <span role="status" className={`text-sm ${live.ready ? "text-success" : "text-warning"}`}>
                {t(live.ready ? `listening.${source.type.startsWith("input.") ? "input" : "other"}` : "listen_starting")}
              </span>
            )}
          </div>
          <ProgressIndicator active={Boolean(live && !live.ready)} />
          {messages.length > 0 && (
            <ul aria-label={t("messages")} className="max-h-80 divide-y divide-border overflow-y-auto rounded-lg border border-border">
              {[...messages].reverse().map((m) => (
                <li key={m.n} className="flex items-start gap-2 px-3 py-1.5">
                  <span className="shrink-0 text-xs text-muted">{m.time}</span>
                  <code className="min-w-0 flex-1 break-all font-mono text-xs">{JSON.stringify(m.message)}</code>
                </li>
              ))}
            </ul>
          )}
          {messages.length > 0 && checked && (
            <p role="status" className={`text-sm ${checked.matches.length ? "text-success" : "text-warning"}`}>
              {t("matches", { count: checked.matches.length, total: messages.length })}
            </p>
          )}
          {sample && (
            <>
              <p className="text-xs text-muted">{t("payload")}</p>
              <pre className="whitespace-pre-wrap break-all rounded-md bg-raised p-2 font-mono text-xs">{JSON.stringify(sample, null, 2)}</pre>
            </>
          )}
          {error && !live && <Alert>{error}</Alert>}
        </Card>
      )}
    </div>
  );
}

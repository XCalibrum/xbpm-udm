// SPDX-License-Identifier: Apache-2.0
/** Na co można nasłuchiwać w urządzeniu: lista tylko do odczytu i szukanie przez AI, czy jest coś jeszcze. */
import { api, humanMessage, ui } from "@xbpm/sdk";
import { Sparkles, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Advice } from "./help";
import { useTexts } from "./texts";

export function useEvents(deviceId) {
  const [state, setState] = useState({ deviceId: null, items: null, available: true });
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [presets, setPresets] = useState([]);

  const reload = useCallback(async () => {
    if (!deviceId) return;
    try {
      const data = await api(`/x/udm/devices/${deviceId}/events`);
      setState({ deviceId, items: data.events, available: data.available });
      setPresets(data.presets);
    } catch (e) {
      setError(humanMessage(e));
    }
  }, [deviceId]);
  useEffect(() => {
    setError(null);
    setResult(null);
    void reload();
  }, [reload]);

  const discover = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const data = await api(`/x/udm/devices/${deviceId}/events/discover`, { method: "POST" });
      setState((s) => ({ ...s, deviceId, items: data.events }));
      setResult(data);
    } catch (e) {
      setError(humanMessage(e));
    } finally {
      setBusy(false);
    }
  };
  // po zmianie urządzenia nie pokazujemy listy poprzedniego
  const current = state.deviceId === deviceId;
  return { items: current ? state.items : null, presets: current ? presets : [], setPresets, available: state.available, error, busy, result, reload, discover };
}

function Discover({ events }) {
  const t = useTexts();
  const { Button, ProgressIndicator } = ui;
  const { busy, result } = events;
  return (
    <div className="space-y-2">
      <Button busy={busy} onClick={events.discover}>
        <Sparkles size={14} aria-hidden />
        {t("discover")}
      </Button>
      <ProgressIndicator active={busy} step={t("discovering")} />
      {result && (
        <p role="status" className="text-sm text-muted">
          {result.added ? t("discovered", { count: result.added }) : t("discovered_none")}
        </p>
      )}
      {result?.rejected.length > 0 && <p className="text-xs text-warning">{t("rejected", { list: result.rejected.join("; ") })}</p>}
      <Advice text={result?.advice} />
    </div>
  );
}

/** Propozycje AI: dodane zostają na liście urządzenia i można je wybrać w usłudze wyzwalającej. */
function Propose({ deviceId, events }) {
  const t = useTexts();
  const { Alert, Button, ProgressIndicator } = ui;
  const [proposal, setProposal] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const run = async (action) => {
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(humanMessage(e));
    }
  };
  const propose = async () => {
    setBusy(true);
    await run(async () => setProposal(await api(`/x/udm/devices/${deviceId}/triggers/propose`, { method: "POST" })));
    setBusy(false);
  };
  const add = (trigger) =>
    run(async () => {
      const { presets } = await api(`/x/udm/devices/${deviceId}/presets`, { method: "POST", body: { trigger } });
      events.setPresets(presets);
      setProposal((p) => p && { ...p, triggers: p.triggers.filter((x) => x !== trigger) });
    });
  return (
    <div className="space-y-2">
      <Button busy={busy} onClick={propose}>
        <Sparkles size={14} aria-hidden />
        {t("propose")}
      </Button>
      <ProgressIndicator active={busy} step={t("proposing")} />
      {error && <Alert>{error}</Alert>}
      {proposal && (
        <section aria-label={t("proposal")} className="space-y-3 rounded-md border border-border p-3">
          <p className="text-sm font-medium">{t("proposal")}</p>
          {proposal.rejected.length > 0 && <p className="text-xs text-warning">{t("rejected", { list: proposal.rejected.join("; ") })}</p>}
          <Advice text={proposal.advice} />
          {!proposal.triggers.length && <p className="text-sm text-muted">{t("no_proposals")}</p>}
          {proposal.triggers.map((trigger) => (
            <div key={trigger.name + trigger.event_name} className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">{trigger.name}</p>
                <p className="text-xs text-muted">{trigger.description}</p>
              </div>
              <Button onClick={() => void add(trigger)}>{t("add_preset")}</Button>
            </div>
          ))}
          <Button onClick={() => setProposal(null)}>{t("cancel")}</Button>
        </section>
      )}
    </div>
  );
}

/** Sekcja „Wyzwalacze” na stronie urządzenia. Usługę na wybranej pozycji zakłada się w usługach wyzwalających. */
export function EventsCard({ deviceId }) {
  const t = useTexts();
  const { Alert, Button, Card, ProgressIndicator } = ui;
  const events = useEvents(deviceId);
  const [error, setError] = useState(null);
  const remove = async (id) => {
    setError(null);
    try {
      const { presets } = await api(`/x/udm/devices/${deviceId}/presets/${id}`, { method: "DELETE" });
      events.setPresets(presets);
    } catch (e) {
      setError(humanMessage(e));
    }
  };
  return (
    <Card title={t("triggers")} info={t("listen_on_info")} collapseKey="udm.events">
      {(error ?? events.error) && <Alert>{error ?? events.error}</Alert>}
      {!events.available && <p className="text-sm text-muted">{t("triggers_old_host")}</p>}
      <ProgressIndicator active={!events.items && !events.error} />
      {events.items && (
        <ul aria-label={t("listen_on")} className="divide-y divide-border">
          {events.items.map((event) => (
            <li key={event.id} className="py-1.5">
              <p className="text-sm font-medium">{event.title ?? (event.source.type === "poll.change" ? t("source.poll.change") : t(`source.${event.source.type}`))}</p>
              <p className="text-xs text-muted">{t(`source_info.${event.source.type}`)}</p>
              {event.command && <p className="break-all font-mono text-xs text-muted">{event.command}</p>}
              {event.missing.map((m) => (
                <p key={m.name} className="text-xs text-warning">{t("helper_missing", { name: m.name })}</p>
              ))}
            </li>
          ))}
        </ul>
      )}
      {events.presets.length > 0 && (
        <ul aria-label={t("presets")} className="divide-y divide-border">
          {events.presets.map(({ id, trigger }) => (
            <li key={id} className="flex items-start gap-2 py-1.5">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">{trigger.name}</p>
                <p className="text-xs text-muted">{trigger.description}</p>
              </div>
              <Button variant="ghost" aria-label={t("preset_remove", { name: trigger.name })} onClick={() => void remove(id)}>
                <Trash2 size={14} aria-hidden />
              </Button>
            </li>
          ))}
        </ul>
      )}
      <Discover events={events} />
      <Propose deviceId={deviceId} events={events} />
    </Card>
  );
}

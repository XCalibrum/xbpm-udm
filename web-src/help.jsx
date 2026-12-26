// SPDX-License-Identifier: Apache-2.0
/** Pomoc przy uruchamianiu urządzenia: AI wyjaśnia błąd, a znany brakujący program instaluje administrator. */
import { api, humanMessage, ui } from "@xbpm/sdk";
import { Sparkles } from "lucide-react";
import { useState } from "react";
import { useTexts } from "./texts";

export function Problem({ deviceId, error, context }) {
  const t = useTexts();
  const { Alert, Button } = ui;
  /** odpowiedź razem z błędem, którego dotyczy: po innym błędzie znika */
  const [reply, setReply] = useState(null);
  const [busy, setBusy] = useState(false);
  if (!error) return null;
  const ask = async () => {
    setBusy(true);
    try {
      const { text } = await api(`/x/udm/devices/${deviceId}/help`, { method: "POST", body: { error: error.slice(0, 2000), context } });
      setReply({ error, text });
    } catch (e) {
      setReply({ error, text: humanMessage(e) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="space-y-2">
      <Alert>{error}</Alert>
      {reply?.error === error ? (
        <Advice text={reply.text} />
      ) : (
        <Button busy={busy} onClick={ask}>
          <Sparkles size={14} aria-hidden />
          {t(busy ? "help_busy" : "help_ask")}
        </Button>
      )}
    </div>
  );
}

export function Advice({ text }) {
  const t = useTexts();
  if (!text) return null;
  return (
    <section aria-label={t("help_title")} className="rounded-md border border-border bg-raised p-3">
      <p className="text-sm font-medium">{t("help_title")}</p>
      <p className="whitespace-pre-wrap break-words text-sm">{text}</p>
    </section>
  );
}

/** Programy, bez których źródło nie zadziała: przycisk nasłuchu doinstaluje je sam albo widać, co zainstalować ręcznie. */
export function Missing({ items }) {
  const t = useTexts();
  const { Alert } = ui;
  return (items ?? []).map((item) => (
    <div key={item.name} className="space-y-2 rounded-md border border-border p-3">
      <p className="text-sm text-warning">{t(item.busy ? "helper_installing" : "helper_missing", { name: item.name })}</p>
      {item.error && <Alert>{item.error}</Alert>}
      {(!item.can_install || item.error) && (
        <p className="text-sm">
          {t("helper_manual")} <code className="break-all font-mono text-xs">{item.command}</code>{" "}
          <a href={item.url} target="_blank" rel="noreferrer" className="link">
            {item.url}
          </a>
        </p>
      )}
    </div>
  ));
}

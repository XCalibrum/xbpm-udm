// SPDX-License-Identifier: Apache-2.0
/** Interfejs dodatku UDM: `Page` (menu MCP → UDM), `Settings` (Ustawienia → Dodatki) i `TriggerForm` (usługi wyzwalające). */
import { api, humanMessage, t as hostText, ui } from "@xbpm/sdk";
import { useEffect, useState } from "react";
import { Route, Routes } from "react-router-dom";
import { CalibratePage } from "./arm";
import { DevicePage, TryPage } from "./device";
import { AddPage, DeviceList, ScanPage } from "./list";
import { useTexts } from "./texts";

export { TriggerForm } from "./triggers";

const RUNTIMES = ["claude-cli", "copilot-cli", "cursor-cli", "openai-compatible"];

export function Page() {
  return (
    <Routes>
      <Route index element={<DeviceList />} />
      <Route path="new/network" element={<AddPage />} />
      <Route path="new/scan" element={<ScanPage />} />
      <Route path=":deviceId" element={<DevicePage />} />
      <Route path=":deviceId/calibrate" element={<CalibratePage />} />
      <Route path=":deviceId/try/:opName" element={<TryPage />} />
    </Routes>
  );
}

export function Settings() {
  const t = useTexts();
  const { Alert, ModelField, ProgressIndicator, Segmented } = ui;
  const [value, setValue] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    api("/x/udm/settings").then(setValue, (e) => setError(humanMessage(e)));
  }, []);
  const save = (next) => {
    setError(null);
    api("/x/udm/settings", { method: "PUT", body: next }).then(setValue, (e) => setError(humanMessage(e)));
  };
  // trasy dodatku widzi tylko administrator serwera, inni dostają komunikat o braku uprawnień
  if (!value) return error ? <Alert>{error}</Alert> : <ProgressIndicator active />;
  return (
    <div className="space-y-3">
      <h3 className="text-sm font-semibold">{t("model")}</h3>
      {error && <Alert>{error}</Alert>}
      <p className="text-sm text-muted">{t("model_runtime")}</p>
      <Segmented
        label={t("model_runtime")}
        value={value.runtime || "system"}
        onChange={(runtime) => save({ runtime: runtime === "system" ? "" : runtime, model: "" })}
        options={[{ value: "system", label: t("model_system") }, ...RUNTIMES.map((r) => ({ value: r, label: hostText(`agent.runtime.${r}`) }))]}
      />
      {value.runtime && <ModelField label={t("model_name")} runtime={value.runtime} value={value.model || null} onChange={(model) => save({ runtime: value.runtime, model: model ?? "" })} />}
    </div>
  );
}

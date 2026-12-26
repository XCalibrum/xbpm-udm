// SPDX-License-Identifier: Apache-2.0
import { api, humanMessage, ui } from "@xbpm/sdk";
import { Cable, Mouse, Network, Plus, Printer, Radar, RefreshCw, Usb } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useTexts } from "./texts";

export const ICONS = { serial: Cable, usb: Usb, printer: Printer, network: Network, input: Mouse };

export function Status({ online }) {
  const t = useTexts();
  return <span className={online ? "font-medium text-success" : "text-muted"}>{online ? `● ${t("online")}` : `○ ${t("offline")}`}</span>;
}

export function DeviceList() {
  const t = useTexts();
  const navigate = useNavigate();
  const { Alert, Button, Modal, Page, TextField, Tile, TileGrid, TileIcon } = ui;
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [dialog, setDialog] = useState(null);
  const [form, setForm] = useState({ host: "", name: "", cidr: "192.168.1.0/24" });
  const [query, setQuery] = useState("");

  const load = useCallback(async (refresh = false) => {
    const data = await api(`/x/udm/devices${refresh ? "?refresh=true" : ""}`);
    setItems(data.items);
  }, []);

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

  useEffect(() => {
    void run(() => load());
    // stan online odświeża się sam
    const timer = setInterval(() => void load().catch(() => undefined), 20000);
    return () => clearInterval(timer);
  }, [load]);

  const add = () =>
    run(async () => {
      const device = await api("/x/udm/devices", { method: "POST", body: { host: form.host.trim(), name: form.name.trim() } });
      setDialog(null);
      navigate(device.id);
    });
  const scan = () =>
    run(async () => {
      const { found } = await api("/x/udm/scan", { method: "POST", body: { cidr: form.cidr.trim() } });
      setDialog(null);
      setNotice(t("scanned", { count: found }));
      await load();
    });

  const shown = (items ?? []).filter((d) => `${d.name} ${d.address}`.toLowerCase().includes(query.trim().toLowerCase()));

  return (
    <Page
      title="UDM"
      actions={
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => setDialog("scan")}>
            <Radar size={14} aria-hidden />
            {t("scan")}
          </Button>
          <Button onClick={() => setDialog("add")}>
            <Plus size={14} aria-hidden />
            {t("add")}
          </Button>
          <Button variant="primary" busy={busy} onClick={() => void run(() => load(true))}>
            <RefreshCw size={14} aria-hidden />
            {t("refresh")}
          </Button>
        </div>
      }
    >
      {error && <Alert>{error}</Alert>}
      {notice && <p className="text-sm text-muted">{notice}</p>}
      <input
        type="search"
        aria-label={t("search")}
        placeholder={t("search")}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        className="w-full max-w-sm rounded-md border border-field bg-surface px-2.5 py-1.5 text-sm text-text"
      />
      {items && !shown.length && <p className="text-sm text-muted">{t("none")}</p>}
      <TileGrid label="UDM">
        {shown.map((d) => (
          <Tile
            key={d.id}
            to={`/addons/udm/${d.id}`}
            mark={<TileIcon icon={ICONS[d.kind]} />}
            title={d.name}
            subtitle={d.address}
            meta={[<Status key="s" online={d.online} />, t(`kind.${d.kind}`), t("operations_count", { count: d.operations })]}
          />
        ))}
      </TileGrid>
      <Modal open={dialog === "add"} onOpenChange={(o) => !o && setDialog(null)} title={t("add_title")} actions={<Button variant="primary" busy={busy} onClick={add}>{t("save")}</Button>}>
        <div className="space-y-3">
          {error && <Alert>{error}</Alert>}
          <TextField label={t("host")} value={form.host} onCommit={(host) => setForm((f) => ({ ...f, host }))} />
          <TextField label={t("name")} value={form.name} onCommit={(name) => setForm((f) => ({ ...f, name }))} />
        </div>
      </Modal>
      <Modal open={dialog === "scan"} onOpenChange={(o) => !o && setDialog(null)} title={t("scan")} actions={<Button variant="primary" busy={busy} onClick={scan}>{t("scan_run")}</Button>}>
        <div className="space-y-3">
          {error && <Alert>{error}</Alert>}
          <TextField label={t("cidr")} value={form.cidr} onCommit={(cidr) => setForm((f) => ({ ...f, cidr }))} />
        </div>
      </Modal>
    </Page>
  );
}

// SPDX-License-Identifier: Apache-2.0
import { api, assistant, humanMessage, t as host, ui, useLocale } from "@xbpm/sdk";
import { Bot, Cable, Mouse, Network, Plus, Printer, Radar, RefreshCw, Usb } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useTexts } from "./texts";

export const ICONS = { serial: Cable, usb: Usb, printer: Printer, network: Network, input: Mouse, sim: Bot };

export function Status({ online }) {
  const t = useTexts();
  return <span className={online ? "font-medium text-success" : "text-muted"}>{online ? `● ${t("online")}` : `○ ${t("offline")}`}</span>;
}

const HOME = "/addons/udm";
// czat na ekranie (nowszy XBPM): bez niego agent zna tylko adres i tytuł
const useList = assistant?.useAssistantList ?? (() => {});
const useForm = assistant?.useAssistantForm ?? (() => {});

/** Podwidok formularza: wysyłka, błąd i powrót na listę, który nie zostawia wypełnionego formularza w historii. */
function useSubmit() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const submit = async (action) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(humanMessage(e));
      setBusy(false);
    }
  };
  return { busy, errors: error ? [error] : [], submit };
}

export function AddPage() {
  const t = useTexts();
  const navigate = useNavigate();
  const { FormPage, InputField } = ui;
  const { busy, errors, submit } = useSubmit();
  const [host, setHost] = useState("");
  const [name, setName] = useState("");
  const add = () =>
    submit(async () => {
      const device = await api("/x/udm/devices", { method: "POST", body: { host: host.trim(), name: name.trim() } });
      navigate(`${HOME}/${device.id}`, { replace: true });
    });
  useForm({ fields: [assistant?.textField("host", t("host"), host, setHost, { required: true }), assistant?.textField("name", t("name"), name, setName)] });
  return (
    <FormPage title={t("add_title")} crumbs={[{ label: "UDM", to: HOME }]} cancelTo={HOME} busy={busy} errors={errors} onSubmit={add}>
      <InputField label={t("host")} required value={host} onChange={setHost} />
      <InputField label={t("name")} value={name} onChange={setName} />
    </FormPage>
  );
}

export function ScanPage() {
  const t = useTexts();
  const navigate = useNavigate();
  const { FormPage, InputField, ProgressIndicator } = ui;
  const { busy, errors, submit } = useSubmit();
  const [cidr, setCidr] = useState("192.168.1.0/24");
  const scan = () =>
    submit(async () => {
      const { found } = await api("/x/udm/scan", { method: "POST", body: { cidr: cidr.trim() } });
      navigate(HOME, { replace: true, state: { found } });
    });
  useForm({ fields: [assistant?.textField("cidr", t("cidr"), cidr, setCidr, { required: true })] });
  return (
    <FormPage title={t("scan")} crumbs={[{ label: "UDM", to: HOME }]} cancelTo={HOME} submitLabel={t("scan_run")} busy={busy} errors={errors} onSubmit={scan}>
      <InputField label={t("cidr")} required value={cidr} onChange={setCidr} />
      <ProgressIndicator active={busy} step={t("scanning")} />
    </FormPage>
  );
}

export function DeviceList() {
  const t = useTexts();
  const found = useLocation().state?.found;
  const navigate = useNavigate();
  const locale = useLocale();
  const { Alert, Button, LinkButton, Page, ProgressIndicator, Tile, TileGrid, TileIcon } = ui;
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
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

  const shown = (items ?? []).filter((d) => `${d.name} ${d.address}`.toLowerCase().includes(query.trim().toLowerCase()));

  useList({
    params: [assistant?.searchParam(host, query, setQuery)],
    total: shown.length,
    items: shown.map((d) => ({ id: d.id, name: d.name })),
    open: `${HOME}/{id}`,
    ready: !!items,
    refresh: () => void load(),
  });

  return (
    <Page
      title="UDM"
      actions={
        <div className="flex flex-wrap gap-2">
          <LinkButton to={`${HOME}/new/scan`}>
            <Radar size={14} aria-hidden />
            {t("scan")}
          </LinkButton>
          <LinkButton to={`${HOME}/new/network`}>
            <Plus size={14} aria-hidden />
            {t("add")}
          </LinkButton>
          <Button variant="primary" busy={busy} onClick={() => void run(() => load(true))}>
            <RefreshCw size={14} aria-hidden />
            {t("refresh")}
          </Button>
        </div>
      }
    >
      {error && <Alert>{error}</Alert>}
      {found !== undefined && <p className="text-sm text-muted">{t("scanned", { count: found })}</p>}
      {/* pierwsze wykrywanie trwa chwilę; ciche odświeżanie w tle nie miga loaderem */}
      <ProgressIndicator active={busy || (!items && !error)} step={t("detecting")} />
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
    </Page>
  );
}

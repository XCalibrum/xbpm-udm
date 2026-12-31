// SPDX-License-Identifier: Apache-2.0
import { api, assistant, humanMessage, t as host, ui } from "@xbpm/sdk";
import { ArrowRight, Bot, Cable, Mouse, Network, Plus, Printer, Radar, RefreshCw, SearchX, Usb } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useTexts } from "./texts";

export const ICONS = { serial: Cable, usb: Usb, printer: Printer, network: Network, input: Mouse, sim: Bot };

export function Status({ online }) {
  const t = useTexts();
  return <span className={online ? "font-medium text-success" : "text-muted"}>{online ? `● ${t("online")}` : `○ ${t("offline")}`}</span>;
}

const HOME = "/addons/udm";
const DEFAULT = { query: "", letter: "", status: "all", kind: "all" };
const SORTS = ["name", "status"];
const STATUSES = ["all", "online", "offline"];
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
  const { Alert, AlphaBar, Button, EmptyState, FilterBar, FilterRow, LinkButton, Page, Pagination, ProgressIndicator, SavedViewsMenu, Segmented, Tile, TileGrid, TileIcon } = ui;
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState(DEFAULT);
  const [page, setPage] = useState(1);
  const [viewId, setViewId] = useState("");
  const [size, setSize] = ui.usePageSize();
  const [sort, setSort] = ui.useListSort(HOME, SORTS, { key: "name", dir: "asc" });
  const saved = ui.useSavedViews(HOME);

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

  const change = (patch) => {
    setFilter((f) => ({ ...f, ...patch }));
    setPage(1);
  };
  const needle = filter.query.trim().toLocaleLowerCase("pl");
  const scoped = (items ?? []).filter(
    (d) =>
      `${d.name} ${d.address}`.toLocaleLowerCase("pl").includes(needle) &&
      (filter.status === "all" || d.online === (filter.status === "online")) &&
      (filter.kind === "all" || d.kind === filter.kind),
  );
  const letters = ui.letterCounts(scoped.map((d) => d.name));
  const sign = sort.dir === "asc" ? 1 : -1;
  const byName = (a, b) => a.name.localeCompare(b.name, "pl");
  // po stanie: najpierw podłączone
  const sorted = scoped
    .filter((d) => ui.matchesLetter(d.name, filter.letter))
    .sort((a, b) => sign * (sort.key === "name" ? byName(a, b) : Number(b.online) - Number(a.online)) || byName(a, b));
  const here = Math.min(page, ui.pageCount(sorted.length, size));
  const shown = ui.pageSlice(sorted, here, size);

  const active = saved.views.find((v) => v.id === viewId);
  const base = active ? active.state : DEFAULT;
  const dirty = Object.keys(DEFAULT).some((k) => filter[k] !== (base[k] ?? DEFAULT[k]));
  const apply = (view) => {
    setFilter({ ...DEFAULT, ...view?.state });
    setViewId(view?.id ?? "");
    setPage(1);
  };
  const pickSort = (key) => setSort({ key, dir: key === sort.key && sort.dir === "asc" ? "desc" : "asc" });
  // rodzaje, które są na liście (i wybrany, także gdy urządzenie właśnie zniknęło)
  const kinds = ["all", ...Object.keys(ICONS).filter((k) => k === filter.kind || (items ?? []).some((d) => d.kind === k))];
  const statusOptions = STATUSES.map((v) => ({ value: v, label: v === "all" ? t("all") : t(v) }));
  const kindOptions = kinds.map((v) => ({ value: v, label: v === "all" ? t("all") : t(`kind.${v}`) }));
  const sortOptions = SORTS.map((v) => ({ value: v, label: v === "name" ? t("name") : t("col_status") }));
  const columns = [
    { id: "kind", label: t("col_kind") },
    { id: "status", label: t("col_status") },
    { id: "operations", label: t("operations") },
  ];
  // urządzenia nie mają autorów ani dat
  const without = ["created", "updated"];
  const activeFilters = [
    ...(filter.status !== "all" ? [t(filter.status)] : []),
    ...(filter.kind !== "all" ? [t(`kind.${filter.kind}`)] : []),
    ...(sort.key !== "name" || sort.dir !== "asc" ? [`${t("sort")}: ${sortOptions.find((o) => o.value === sort.key)?.label}`] : []),
  ];

  useList({
    params: [
      assistant?.searchParam(host, filter.query, (query) => change({ query })),
      assistant?.letterParam(host, filter.letter, letters, (letter) => change({ letter })),
      { key: "status", label: t("col_status"), value: filter.status, set: (status) => change({ status }), options: statusOptions },
      { key: "kind", label: t("col_kind"), value: filter.kind, set: (kind) => change({ kind }), options: kindOptions },
      { key: "sort", label: t("sort"), value: sort.key, set: (k) => k !== sort.key && pickSort(k), options: sortOptions },
      ...(assistant?.pageParams(host, here, setPage, size, (s) => (setSize(s), setPage(1)), ui.PAGE_SIZES?.tiles ?? [size]) ?? []),
    ],
    total: sorted.length,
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
      {items && items.length > 0 && (
        <>
          <FilterBar
            viewToggle
            columns={columns}
            without={without}
            extra={
              <SavedViewsMenu
                views={saved.views}
                activeId={viewId}
                dirty={dirty}
                onApply={apply}
                onSave={(name, id) => setViewId(saved.save(name, filter, id).id)}
                onRemove={(id) => {
                  saved.remove(id);
                  apply(null);
                }}
              />
            }
            search={filter.query}
            onSearch={(query) => change({ query })}
            searchLabel={t("search")}
            label={t("filters")}
            active={activeFilters}
          >
            <FilterRow label={t("col_status")}>
              <Segmented label={t("col_status")} value={filter.status} onChange={(status) => change({ status })} options={statusOptions} />
            </FilterRow>
            <FilterRow label={t("col_kind")}>
              <Segmented label={t("col_kind")} value={filter.kind} onChange={(kind) => change({ kind })} options={kindOptions} />
            </FilterRow>
            <FilterRow label={t("sort")}>
              <Segmented label={t("sort")} value={sort.key} onChange={pickSort} options={sortOptions} />
            </FilterRow>
          </FilterBar>
          <AlphaBar top letters={letters} value={filter.letter} onChange={(letter) => change({ letter })} />
        </>
      )}
      {items && !items.length && <EmptyState icon={Radar} text={t("none")} />}
      {items && items.length > 0 && !sorted.length && <EmptyState icon={SearchX} text={t("none_found")} />}
      {shown.length > 0 && (
        <TileGrid label="UDM" columns={columns} without={without} sort={{ keys: SORTS, key: sort.key, dir: sort.dir, onSort: pickSort }}>
          {shown.map((d) => (
            <Tile
              key={d.id}
              to={`${HOME}/${d.id}`}
              mark={<TileIcon icon={ICONS[d.kind]} />}
              title={d.name}
              subtitle={d.address}
              meta={[<Status key="s" online={d.online} />, t(`kind.${d.kind}`), t("operations_count", { count: d.operations })]}
              cells={{ kind: t(`kind.${d.kind}`), status: <Status online={d.online} />, operations: d.operations }}
              main={{ text: host("common.open"), name: d.name, icon: ArrowRight, to: `${HOME}/${d.id}` }}
            />
          ))}
        </TileGrid>
      )}
      <Pagination top page={here} size={size} total={sorted.length} onPage={setPage} onSize={(s) => (setSize(s), setPage(1))} />
    </Page>
  );
}

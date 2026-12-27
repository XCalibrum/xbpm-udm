// SPDX-License-Identifier: Apache-2.0
/** Ramię i kamera: wybór kamery, wysokości i wymiary, zdjęcie oraz kalibracja przez klikanie końcówki chwytaka. */
import { api, humanMessage, ui } from "@xbpm/sdk";
import { Camera, Crosshair, Move, OctagonX, RotateCcw } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useTexts } from "./texts";

const HOME = "/addons/udm";
const HEIGHTS = ["block_h", "grasp_z", "safe_z"];
const VENDOR = ["base_h", "upper", "fore", "base_center", "claw_open", "claw_closed"];

/** Działanie z loaderem i błędem. */
function useAction() {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState(null);
  const run = useCallback(async (key, action) => {
    setBusy(key);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(humanMessage(e));
    } finally {
      setBusy("");
    }
  }, []);
  return { busy, error, run };
}

function Photo({ deviceId }) {
  const t = useTexts();
  const { Alert, Button, ProgressIndicator } = ui;
  const { busy, error, run } = useAction();
  const [shot, setShot] = useState(null);
  return (
    <div className="space-y-2">
      <Button busy={Boolean(busy)} onClick={() => run("photo", async () => setShot((await api(`/x/udm/devices/${deviceId}/photo`, { method: "POST" })).image))}>
        <Camera size={14} aria-hidden />
        {t("arm.photo")}
      </Button>
      <ProgressIndicator active={Boolean(busy)} step={t("arm.taking")} />
      {error && <Alert>{error}</Alert>}
      {shot && <img src={shot} alt={t("arm.photo_alt")} className="w-full max-w-2xl rounded-md border border-border" />}
    </div>
  );
}

function CameraCard({ deviceId, state, onChange }) {
  const t = useTexts();
  const { Alert, Button, Card, LinkButton, PickerChoiceField, ProgressIndicator, TextField } = ui;
  const { busy, error, run } = useAction();
  const simName = t("arm.sim_camera");
  const source = useMemo(() => ({ path: `/x/udm/cameras?arm_id=${deviceId}`, toItem: (d) => (d.id === "sim" ? { id: d.id, label: simName } : { id: d.id, label: d.name, detail: d.address }) }), [deviceId, simName]);
  const camera = state.camera;
  const config = camera?.config ?? {};
  const choose = (camera_id, extra = {}) => run("camera", async () => onChange(await api(`/x/udm/devices/${deviceId}/camera`, { method: "PUT", body: { ...config, camera_id, ...extra } })));
  return (
    <Card title={t("arm.camera_card")} collapseKey="udm.arm.camera">
      <PickerChoiceField
        label={t("arm.camera")}
        source={source}
        value={camera?.id ?? null}
        currentLabel={camera?.id === "sim" ? t("arm.sim_camera") : camera?.name}
        onChange={(id) => choose(id)}
        noneLabel={t("arm.choose_camera")}
        empty={<p className="text-sm text-muted">{t("arm.no_cameras")}</p>}
      />
      {camera?.kind === "network" && (
        <>
          <TextField label={t("arm.scheme")} value={config.scheme ?? "rtsp"} onCommit={(scheme) => choose(camera.id, { scheme: scheme.trim() })} />
          <TextField label={t("arm.port")} value={String(config.port ?? 554)} onCommit={(port) => choose(camera.id, { port: Number(port) })} />
          <TextField label={t("arm.path")} value={config.path ?? "/"} onCommit={(path) => choose(camera.id, { path: path.trim() })} />
        </>
      )}
      {!camera && <Alert>{t("arm.need_camera")}</Alert>}
      {camera && !state.calibration && <Alert>{t("arm.not_calibrated")}</Alert>}
      {state.calibration && <p className="text-sm text-success">{t("arm.calibrated", { error: state.calibration.max_error })}</p>}
      {camera && (
        <div className="flex flex-wrap gap-2">
          <LinkButton variant={state.calibration ? undefined : "primary"} to={`${HOME}/${deviceId}/calibrate`}>
            <Crosshair size={14} aria-hidden />
            {state.calibration ? t("arm.recalibrate") : t("arm.calibrate")}
          </LinkButton>
          {state.calibration && (
            <Button variant="ghost" onClick={() => run("drop", async () => {
              await api(`/x/udm/devices/${deviceId}/calibration`, { method: "DELETE" });
              onChange({ ...state, calibration: null });
            })}>
              {t("arm.drop_calibration")}
            </Button>
          )}
        </div>
      )}
      <ProgressIndicator active={Boolean(busy)} />
      {error && <Alert>{error}</Alert>}
      {camera && <Photo deviceId={deviceId} />}
    </Card>
  );
}

function SettingsCard({ deviceId, state, onChange }) {
  const t = useTexts();
  const { Alert, Button, Card, ProgressIndicator, TextField } = ui;
  const { busy, error, run } = useAction();
  const save = (body) => run("save", async () => onChange(await api(`/x/udm/devices/${deviceId}/arm-settings`, { method: "PUT", body })));
  const names = [...HEIGHTS, ...(state.driver === "acebott" && !state.simulator ? VENDOR : [])];
  return (
    <Card title={t("arm.settings_card")} collapseKey="udm.arm.settings" info={t("arm.settings_info")}>
      <p className="text-sm text-muted">
        {t(`arm.driver.${state.driver}`)}
        {state.port ? ` · ${t("arm.port")} ${state.port}` : ""}
      </p>
      {names.map((name) => (
        <TextField key={name} label={t(`arm.setting.${name}`)} value={String(state.settings[name])} onCommit={(value) => Number.isFinite(Number(value.replace(",", "."))) && save({ settings: { [name]: Number(value.replace(",", ".")) } })} />
      ))}
      <ProgressIndicator active={Boolean(busy)} />
      {error && <Alert>{error}</Alert>}
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => run("stop", () => api(`/x/udm/devices/${deviceId}/arm-stop`, { method: "POST" }))}>
          <OctagonX size={14} aria-hidden />
          {t("arm.stop")}
        </Button>
        {state.simulator && (
          <Button variant="ghost" onClick={() => run("reset", () => api(`/x/udm/devices/${deviceId}/sim-reset`, { method: "POST" }))}>
            <RotateCcw size={14} aria-hidden />
            {t("arm.sim_reset")}
          </Button>
        )}
      </div>
    </Card>
  );
}

/** Na stronie urządzenia: sekcje ramienia albo, dla kamery, stan jej ramienia. `version` wymusza odczyt. */
export function ArmSection({ deviceId, version }) {
  const t = useTexts();
  const { Alert, Card, LinkButton, ProgressIndicator } = ui;
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    api(`/x/udm/devices/${deviceId}/arm`).then(setState, (e) => setError(humanMessage(e)));
  }, [deviceId, version]);
  if (error) return <Alert>{error}</Alert>;
  if (!state) return <ProgressIndicator active />;
  if (state.role === "arm")
    return (
      <>
        <CameraCard deviceId={deviceId} state={state} onChange={setState} />
        <SettingsCard deviceId={deviceId} state={state} onChange={setState} />
      </>
    );
  if (state.role !== "camera") return null;
  const found = state.arm;
  return (
    <Card title={t("arm.camera_card")} collapseKey="udm.arm.camera">
      {found ? (
        <>
          <p className="text-sm">{t("arm.works_with", { name: found.name })}</p>
          {found.calibrated ? <p className="text-sm text-success">{t("arm.calibrated_short")}</p> : <Alert>{t("arm.not_calibrated")}</Alert>}
          {!found.allow_writes && <p className="text-sm text-warning">{t("arm.arm_writes_off")}</p>}
          <div>
            <LinkButton variant={found.calibrated ? undefined : "primary"} to={`${HOME}/${found.id}/calibrate`}>
              <Crosshair size={14} aria-hidden />
              {found.calibrated ? t("arm.recalibrate") : t("arm.calibrate")}
            </LinkButton>
          </div>
        </>
      ) : (
        <p className="text-sm text-muted">{t("arm.no_arm")}</p>
      )}
      <Photo deviceId={deviceId} />
    </Card>
  );
}

/** Kalibracja: ramię jedzie w znane punkty, a użytkownik klika końcówkę chwytaka na zdjęciu. */
export function CalibratePage() {
  const t = useTexts();
  const navigate = useNavigate();
  const { deviceId } = useParams();
  const { Alert, Button, Card, Page, ProgressIndicator, Switch } = ui;
  const base = `/x/udm/devices/${deviceId}`;
  const [device, setDevice] = useState(null);
  const [points, setPoints] = useState(null);
  const [index, setIndex] = useState(0);
  const [clicked, setClicked] = useState({});
  const [shot, setShot] = useState(null);
  const [result, setResult] = useState(null);
  const { busy, error, run } = useAction();

  useEffect(() => {
    void run("load", async () => {
      setDevice(await api(base));
      setPoints((await api(`${base}/calibration`)).points);
    });
  }, [base, run]);

  const crumbs = [{ label: "UDM", to: HOME }, { label: device?.name ?? "…", to: `${HOME}/${deviceId}` }];
  const point = points?.[index];
  const done = Object.keys(clicked).length;
  const take = () =>
    run("move", async () => {
      setShot(null);
      await api(`${base}/calibration/move`, { method: "POST", body: point });
      setShot((await api(`${base}/photo`, { method: "POST" })).image);
    });
  const click = (event) => {
    const box = event.currentTarget.getBoundingClientRect();
    const u = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width));
    const v = Math.min(1, Math.max(0, (event.clientY - box.top) / box.height));
    setClicked((c) => ({ ...c, [index]: { ...point, u, v } }));
    setResult(null);
  };
  const go = (next) => {
    setIndex(next);
    setShot(null);
  };
  const save = () =>
    run("save", async () => {
      setResult((await api(`${base}/calibration`, { method: "PUT", body: { points: Object.values(clicked) } })).calibration);
    });
  const mark = clicked[index];

  return (
    <Page title={t("arm.calibrate")} crumbs={crumbs}>
      {error && <Alert>{error}</Alert>}
      {!points && !error && <ProgressIndicator active />}
      {device && !device.allow_writes && (
        <Card title={t("writes")} collapseKey="udm.calibrate.writes">
          <Switch label={t("writes")} info={t("writes_info")} checked={device.allow_writes} onChange={(allow_writes) => run("writes", async () => setDevice(await api(base, { method: "PATCH", body: { allow_writes } })))} />
        </Card>
      )}
      {point && (
        <Card title={t("arm.point", { index: index + 1, total: points.length })} collapseKey="udm.calibrate.point">
          <p className="text-sm text-muted">{t("arm.calibrate_how")}</p>
          <p className="text-sm">x {point.x} mm · y {point.y} mm</p>
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" busy={busy === "move"} disabled={!device?.allow_writes} onClick={take}>
              <Move size={14} aria-hidden />
              {t("arm.go")}
            </Button>
            <Button disabled={index === 0} onClick={() => go(index - 1)}>
              {t("arm.previous")}
            </Button>
            <Button disabled={index >= points.length - 1} onClick={() => go(index + 1)}>
              {mark ? t("arm.next") : t("arm.skip")}
            </Button>
          </div>
          <ProgressIndicator active={busy === "move"} step={t("arm.moving")} />
          {shot && (
            <div className="relative w-full max-w-3xl">
              <img src={shot} alt={t("arm.click_alt")} onClick={click} className="block w-full cursor-crosshair rounded-md border border-border" />
              {mark && <span aria-hidden className="pointer-events-none absolute h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-danger" style={{ left: `${mark.u * 100}%`, top: `${mark.v * 100}%` }} />}
            </div>
          )}
          {mark && <p role="status" className="text-sm text-success">{t("arm.marked")}</p>}
        </Card>
      )}
      {points && (
        <Card title={t("arm.save_card")} collapseKey="udm.calibrate.save">
          <p className="text-sm">{t("arm.marked_count", { count: done, total: points.length })}</p>
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" busy={busy === "save"} disabled={done < 4} onClick={save}>
              {t("arm.compute")}
            </Button>
            <Button onClick={() => navigate(`${HOME}/${deviceId}`)}>{t("arm.finish")}</Button>
          </div>
          <ProgressIndicator active={busy === "save"} />
          {result && (
            <p role="status" className={result.max_error > 10 ? "text-sm text-warning" : "text-sm text-success"}>
              {t("arm.result", { error: result.max_error, list: result.errors.join(", ") })}
              {result.max_error > 10 ? ` ${t("arm.result_bad")}` : ""}
            </p>
          )}
        </Card>
      )}
    </Page>
  );
}

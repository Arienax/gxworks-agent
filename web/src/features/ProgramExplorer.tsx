// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import { memo, useEffect, useMemo, useRef, useState } from "react";
import { Search } from "lucide-react";
import { useResource } from "../lifecycle/useResource";
import { Button } from "../components/ui";
import { ChangeSummary } from "./ChangeSummary";
import { groupDeviceComments } from "./deviceGroups";
import "./explorer.css";

import type { ApiSchema } from "../api/client";
export type ExploreNetwork = ApiSchema["ExploreNetwork"];
type Exploration = ApiSchema["Exploration"];

type Props = {
  pid: string;
  vid: string;
  program?: string;
  proposalId?: string;
  jobId?: string;
  refreshKey?: unknown;
  changeSummary?: Record<string, unknown>;
  theme: "dark" | "light";
  selectedNetwork?: string;
  initialAddress?: string;
  onNetwork: (id: string) => void;
  t: (s: string) => string;
};

export const ProgramExplorer = memo(function ProgramExplorer({
  pid,
  vid,
  program,
  proposalId,
  jobId,
  refreshKey,
  changeSummary,
  theme,
  selectedNetwork,
  initialAddress,
  onNetwork,
  t,
}: Props) {
  const path = proposalId
    ? `/proposals/${proposalId}/explorer`
    : jobId
      ? `/jobs/${jobId}/explorer`
      : `/projects/${pid}/versions/${vid}/explorer`;
  const { value: data, error: readError } = useResource<Exploration>(
    `${path}?${new URLSearchParams({ theme, ...(program && !proposalId && !jobId ? { program } : {}) })}`,
    refreshKey,
  );
  const [imageError, setImageError] = useState("");
  const error = readError || imageError;
  const image = useMemo(
    () => (data ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(data.svg)}` : ""),
    [data?.svg],
  );
  const [query, setQuery] = useState(""),
    [address, setAddress] = useState(""),
    [zoom, setZoom] = useState(1);
  const [selected, setSelected] = useState(selectedNetwork || "");
  // One expanded device family at a time; a search reveals its own matches.
  const [openFamilies, setOpenFamilies] = useState<Record<string, boolean>>({});
  const targets = useRef<Record<string, HTMLButtonElement | null>>({});
  useEffect(() => {
    if (data) {
      setImageError("");
      setSelected(
        (old) =>
          selectedNetwork ||
          (data.networks.some((n) => n.id === old) ? old : data.networks[0]?.id) ||
          "",
      );
    }
  }, [data]);
  useEffect(() => {
    if (selectedNetwork) {
      setSelected(selectedNetwork);
      targets.current[selectedNetwork]?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }, [selectedNetwork]);
  useEffect(() => {
    if (initialAddress) {
      setAddress(initialAddress);
      setQuery(initialAddress);
    }
  }, [initialAddress]);
  function select(id: string) {
    setSelected(id);
    onNetwork(id);
    targets.current[id]?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  if (error && !data)
    return (
      <p role="alert" className="panel-empty">
        {error}
      </p>
    );
  if (!data) return <p className="panel-empty">{t("正在读取程序引用")}</p>;
  const current = data.networks.find((n) => n.id === selected);
  const device = data.devices[address];
  const matches = Object.entries(data.devices).filter(
    ([a, d]) =>
      !query || `${a} ${d.comment || ""}`.toLowerCase().includes(query.trim().toLowerCase()),
  );
  const families = groupDeviceComments(matches);
  const searching = query.trim().length > 0;
  return (
    <div className="program-explorer">
      {error && <p role="alert">{error}</p>}
      {changeSummary && <ChangeSummary summary={changeSummary} t={t} />}
      <div className="explorer-toolbar">
        <label className="explorer-search">
          <Search size={13} aria-hidden="true" />
          <input
            aria-label={t("搜索地址或注释")}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t("地址或注释")}
          />
        </label>
        <div className="explorer-zoom">
          <Button aria-label={t("缩小")} title={t("缩小")} onClick={() => setZoom((z) => Math.max(0.5, z - 0.25))}>−</Button>
          <Button aria-label={t("重置")} title={t("重置")} onClick={() => setZoom(1)}>{Math.round(zoom * 100)}%</Button>
          <Button aria-label={t("放大")} title={t("放大")} onClick={() => setZoom((z) => Math.min(3, z + 0.25))}>+</Button>
        </div>
      </div>
      <div className="explorer-main">
        <div className="explorer-canvas">
          <div className="explorer-drawing" style={{ width: `${zoom * 100}%` }}>
            <img
              src={image}
              alt={t("可选择网络与地址的梯形图")}
              onError={() => setImageError(t("梯形图加载失败，请点击“刷新结果 / 重绘梯形图”。"))}
            />
            {data.networks.map((n) => (
              <button
                ref={(el) => {
                  targets.current[n.id] = el;
                }}
                key={n.id}
                className={`network-target ${selected === n.id ? "selected" : ""}`}
                style={{
                  top: `${(n.bounds.top / data.height) * 100}%`,
                  height: `${(n.bounds.height / data.height) * 100}%`,
                }}
                aria-label={`${t("选择网络")} ${n.id}`}
                aria-pressed={selected === n.id}
                title={`${n.id} ${n.comment || ""}`}
                onClick={() => select(n.id)}
              />
            ))}
            {data.address_targets.map((a, i) => (
              <button
                key={i}
                className={`address-target ${address === a.address ? "selected" : ""}`}
                style={{
                  left: `${(a.x / data.width) * 100}%`,
                  top: `${(a.y / data.height) * 100}%`,
                  width: `${(a.width / data.width) * 100}%`,
                  height: `${(a.height / data.height) * 100}%`,
                }}
                aria-label={`${t("查看引用")} ${a.address}`}
                title={`${a.address} ${data.devices[a.address]?.comment || ""}`}
                onClick={() => {
                  setAddress(a.address);
                  setQuery(a.address);
                }}
              />
            ))}
          </div>
        </div>
        <aside className="explorer-detail">
          <details className="explorer-card" open>
            <summary><h3>{t("软元件注释")}</h3></summary>
            <div className="explorer-card-body">
              <div className="address-groups">
                {families.map((family) => {
                  const expanded = searching
                    ? openFamilies[family.family] ?? true
                    : !!openFamilies[family.family];
                  return (
                    <details
                      key={family.family}
                      className="address-group"
                      open={expanded}
                      onToggle={(event) => {
                        const open = (event.currentTarget as HTMLDetailsElement).open;
                        setOpenFamilies((old) =>
                          old[family.family] === open ? old : { ...old, [family.family]: open });
                      }}
                    >
                      <summary>
                        <strong>{family.family || "—"}</strong>
                        <span className="address-group-label">{t(family.label)}</span>
                        <span className="address-group-count">{family.count}</span>
                      </summary>
                      <div className="address-results">
                        {family.entries.map(([a, d]) => (
                          <button
                            key={a}
                            className={address === a ? "selected" : ""}
                            onClick={() => setAddress(a)}
                          >
                            <strong>{a}</strong> {d.comment || t("未填写注释")}
                          </button>
                        ))}
                      </div>
                    </details>
                  );
                })}
                {!families.length && <p>{t("没有匹配地址")}</p>}
              </div>
              {device && (
                <div>
                  <h4>
                    {address} · {device.comment || t("未填写注释")}
                  </h4>
                  {(
                    [
                      ["读取位置", device.read_by],
                      ["写入位置", device.written_by],
                    ] as [string, string[]][]
                  ).map(([label, refs]) => (
                    <div key={label}>
                      <p>{t(label)}</p>
                      <div className="reference-buttons">
                        {refs.length ? (
                          refs.map((id) => (
                            <Button key={id} onClick={() => select(id)}>
                              {id}
                            </Button>
                          ))
                        ) : (
                          <span className="muted">{t("当前程序无此类引用")}</span>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </details>
          {current && (
            <details className="explorer-card" open>
              <summary><h3>{t("网络详情")}</h3></summary>
              <div className="explorer-card-body">
                <h4>
                  {current.id} · {t("网络")} {current.bounds.display_number}
                </h4>
                <p>{current.comment || t("未填写注释")}</p>
                <dl className="kv">
                  <dt>{t("读取")}</dt>
                  <dd>{current.reads.join(", ") || "—"}</dd>
                  <dt>{t("写入")}</dt>
                  <dd>{current.writes.join(", ") || "—"}</dd>
                </dl>
                <h4>{t("指令")}</h4>
                <ol className="instruction-list">
                  {current.instructions.map((inst, i) => (
                    <li key={i}>
                      <code>
                        {inst.op} {(inst.args || []).join(" ")}
                      </code>
                    </li>
                  ))}
                </ol>
              </div>
            </details>
          )}
        </aside>
      </div>
      <nav className="network-strip" aria-label={t("程序网络")}>
        {data.networks.map((n) => (
          <button
            key={n.id}
            className={selected === n.id ? "active" : ""}
            onClick={() => select(n.id)}
          >
            {n.id}
          </button>
        ))}
      </nav>
    </div>
  );
});

export type IssueContext = { id: string; title: string; addresses: string[]; planId?: string };

export function IssueCards({
  pid,
  vid,
  reportId,
  readOnly,
  onNetwork,
  onTest,
  t,
  refreshKey = 0,
}: {
  pid: string;
  vid: string;
  reportId?: string;
  readOnly: boolean;
  onNetwork: (id: string, address?: string) => void;
  onTest: (issue: IssueContext) => void;
  t: (s: string) => string;
  refreshKey?: number;
}) {
  const { value, error, loading } = useResource<ApiSchema["IssueList"]>(
    `/projects/${pid}/versions/${vid}/issues${reportId ? `?report_id=${encodeURIComponent(reportId)}` : ""}`,
    refreshKey,
  );
  const issues = value?.issues || [];
  if (error && !value) return <p role="alert">{error}</p>;
  if (loading) return <p>{t("正在读取问题证据")}</p>;
  return (
    <div className="issue-cards">
      {error && <p role="alert">{error}</p>}
      {issues.length ? (
        issues.map((issue) => (
          <article className="issue-card" key={issue.id}>
            <header>
              <span className={`issue-severity ${issue.severity}`}>{t(issue.severity)}</span>
              <strong>{issue.title}</strong>
              <small>{issue.source}</small>
            </header>
            <p>{issue.message}</p>
            <div className="reference-buttons">
              {issue.networks.map((id) => (
                <Button key={id} onClick={() => onNetwork(id, issue.addresses[0])}>
                  {id}
                </Button>
              ))}
              {issue.addresses.map((a) => (
                <Button key={a} onClick={() => onNetwork(issue.networks[0] || "", a)}>
                  {a}
                </Button>
              ))}
            </div>
            {issue.unresolved_networks.length > 0 && (
              <p>
                {t("无法定位的网络")}：{issue.unresolved_networks.join(", ")}
              </p>
            )}
            <details open>
              <summary>{t("证据")}</summary>
              {issue.evidence.length ? (
                <ul>
                  {issue.evidence.map((e, i) => (
                    <li key={i}>{typeof e === "string" ? e : JSON.stringify(e)}</li>
                  ))}
                </ul>
              ) : (
                <p className="muted">{t("暂无执行记录")}</p>
              )}
            </details>
            <p>{issue.suggestion}</p>
            {!!issue.tests?.length && (
              <section>
                <p>{t("已关联复现方案")}</p>
                <div className="reference-buttons">
                  {issue.tests.map((plan) => (
                    <Button
                      key={plan.plan_id}
                      aria-label={`${t("打开复现方案")} ${plan.plan_id}`}
                      onClick={() =>
                        onTest({
                          id: issue.id,
                          title: issue.title,
                          addresses: issue.addresses,
                          planId: plan.plan_id,
                        })
                      }
                    >
                      {plan.test_names.join(" · ")} · {plan.plan_id.slice(-8)}
                    </Button>
                  ))}
                </div>
              </section>
            )}
            <Button
              disabled={readOnly}
              onClick={() =>
                onTest({ id: issue.id, title: issue.title, addresses: issue.addresses })
              }
            >
              {t("设计复现测试")}
            </Button>
          </article>
        ))
      ) : (
        <p className="muted">{t("暂无问题记录")}</p>
      )}
    </div>
  );
}

// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).
/// <reference types="vite/client" />

import { Download, Github } from "lucide-react";
// Keep license downloads local to this build, including in offline installations.
import licenseUrl from "../../../LICENSE?url&inline";
import termsUrl from "../../../ADDITIONAL-TERMS.md?url&inline";
import { Modal } from "../components/ui";

export const AUTHOR_NAME = "Arienax";
export const AUTHOR_URL = "https://github.com/Arienax";
export const PROJECT_URL = "https://github.com/Arienax/gxworks-agent";
export const COPYRIGHT_NOTICE = "© 2026 Arienax";
export const LICENSE_NAME = "AGPL-3.0-only";

export function AboutDialog({
  open,
  onClose,
  t,
}: {
  open: boolean;
  onClose: () => void;
  t: (key: string) => string;
}) {
  return (
    <Modal
      open={open}
      onOpenChange={(value) => !value && onClose()}
      title={t("关于 GXWorks Agent")}
      description={t("作者、版权与来源")}
    >
      <section className="about-dialog">
        <p>
          <strong>GXWorks Agent</strong>
        </p>
        <p className="muted">
          {t(
            "GXWorks Agent 将三菱 PLC 工程上下文、按 CPU 组织的指令事实与 GX Works2 原生操作整合为本地工具链。",
          )}
        </p>
        <dl>
          <dt>{t("版权所有")}</dt>
          <dd>{COPYRIGHT_NOTICE}</dd>
          <dt>{t("原作者")}</dt>
          <dd>
            <a href={AUTHOR_URL} target="_blank" rel="noopener noreferrer">
              {AUTHOR_NAME}
            </a>
          </dd>
          <dt>{t("原始仓库")}</dt>
          <dd>
            <a href={PROJECT_URL} target="_blank" rel="noopener noreferrer">
              <Github size={14} /> {PROJECT_URL.replace("https://", "")}
            </a>
          </dd>
          <dt>{t("许可协议")}</dt>
          <dd>
            <a href={licenseUrl} download="LICENSE.txt">
              <Download size={14} aria-hidden="true" /> {t("下载")} {LICENSE_NAME}
            </a>
          </dd>
          <dt>{t("附加条款")}</dt>
          <dd>
            <a href={termsUrl} download="ADDITIONAL-TERMS.md">
              <Download size={14} aria-hidden="true" /> {t("下载")} ADDITIONAL-TERMS.md
            </a>
          </dd>
        </dl>
        <p>{t("您可依照 AGPLv3 及适用的附加条款再分发本软件。除法律规定或另有约定外，本软件不附带任何担保。")}</p>
        <p className="muted">
          {t("本版本的许可、附加条款和署名详见随附的 LICENSE、ADDITIONAL-TERMS.md 和 NOTICE 文件。")}
        </p>
      </section>
    </Modal>
  );
}

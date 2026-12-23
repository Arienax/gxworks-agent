// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import { createContext, useContext } from "react";

export const PanelVisibility = createContext(true);
export const usePanelVisible = () => useContext(PanelVisibility);

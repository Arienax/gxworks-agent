// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles.css";
import "./workbench/workbench.css";

createRoot(document.getElementById("root")!).render(<App />);

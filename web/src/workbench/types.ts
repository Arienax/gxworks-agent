// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import type { Dispatch, SetStateAction } from "react";
export type Translate = (message: string) => string;
export type Setter<T> = Dispatch<SetStateAction<T>>;
export type Navigation = { setTab: Setter<string>; setPanel: Setter<string>; setModal: Setter<string> };

// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import type { ApiSchema } from "../api/client";
export type Value = number | string | boolean | null;
export type Expectation = ApiSchema["Expectation"];
export type Step = ApiSchema["SimulationStep"];
export type TestCase = ApiSchema["SimulationTest"];
export type Suite = ApiSchema["SimulationSuite"];
export type Plan = ApiSchema["SimulationPlan"];
export type RequirementRun = ApiSchema["RequirementRun"];
export type Requirement = ApiSchema["Requirement"];
export type EditorMetadata = ApiSchema["SimulationEditor"];
export type Workbench = ApiSchema["SimulationWorkbench"];
export type Observation = ApiSchema["Observation"];
export type ReplayCase = ApiSchema["ReplayCase"];
export type Replay = ApiSchema["SimulationReplay"];
export type SimulationIssueContext = { id: string; title: string; addresses: string[] };

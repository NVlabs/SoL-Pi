// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Pi extension for the three resident engines.
import { createBridge } from "./bridge.mjs";

export default createBridge({ schemaFile: "schema/studio_tools.json" });

// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Pi extension for W17 by default, or a matching schema and stdio executable.
import { resolve } from "node:path";
import { createBridge } from "./bridge.mjs";

const { STUDIO_SCHEMA, STUDIO_SERVER_CMD } = process.env;
if (Boolean(STUDIO_SCHEMA) !== Boolean(STUDIO_SERVER_CMD)) {
  throw new Error("Set STUDIO_SCHEMA and STUDIO_SERVER_CMD together");
}

export default createBridge({
  workflow: true,
  schemaFile: STUDIO_SCHEMA ? resolve(STUDIO_SCHEMA) : "schema/studio_w17_tools.json",
  command: STUDIO_SERVER_CMD,
});

// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
import { createBridge } from "./bridge.mjs";

export default createBridge({
  workflow: true,
  profile: "w10-code",
  schemaFile: "schema/studio_film_tools.json",
});

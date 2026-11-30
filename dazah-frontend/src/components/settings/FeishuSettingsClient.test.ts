import { describe, expect, it } from "vitest"
import { agentManagementTabKeys } from "./FeishuSettingsClient"

describe("Agent settings navigation", () => {
  it("keeps runtime diagnostics and removes channel configuration", () => {
    expect(agentManagementTabKeys).toEqual([
      "overview", "module-coverage", "tools", "authorizations", "trace",
    ])
  })
})

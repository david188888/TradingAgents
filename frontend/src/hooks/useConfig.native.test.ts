import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import type { ConfigResponseDTO } from "../api/contracts";
import { getConfig } from "../api/client";
import { useConfig } from "./useConfig";
vi.mock("../api/client", () => ({ getConfig: vi.fn() }));
const mockedGetConfig = vi.mocked(getConfig);
function configResponse(): ConfigResponseDTO {
  return {
    providers: [
      {
        id: "openai",
        configured: true,
        requires_api_key: true,
        custom_model_allowed: true,
        models: {
          quick: [{ id: "gpt-4o-mini", label: "gpt-4o-mini" }],
          deep: [{ id: "gpt-4o", label: "gpt-4o" }],
        },
      },
    ],
    configured_keys: { openai: true },
    output_languages: ["zh", "en"],
    checkpoint_available: true,
    wind: { enabled: false, configured: false, capabilities: [] },
    research_profiles: { evidence_v1: { supported: true, reason: null } },
    defaults: {
      llm_provider: "openai",
      quick_think_llm: "gpt-4o-mini",
      deep_think_llm: "gpt-4o",
      output_language: "zh",

    },
  };
}


beforeEach(() => vi.clearAllMocks());
async function mount(config = configResponse()) {
  mockedGetConfig.mockResolvedValue(config);
  const hook = renderHook(() => useConfig());
  await waitFor(() => expect(hook.result.current.config).not.toBeNull());
  act(() => hook.result.current.setTicker("600803"));
  return hook;
}
it("creates native company research with normalized scheduling regardless of legacy config defaults", async () => {
  const { result } = await mount();
  expect(result.current.buildRequest()).toMatchObject({ ticker: "600803", research_profile: "evidence_v1",  });
});
it("lets the server resolve the current date for single and batch creation", async () => {
  const {result} = await mount();
  expect(result.current.buildRequest()).not.toHaveProperty("analysis_date");
  expect(result.current.buildRequestForTicker("002130")).not.toHaveProperty("analysis_date");
});
it("keeps an optional focus in the single company workflow and uses the same scope for batch", async () => {
  const {result} = await mount();
  act(() => result.current.setResearchQuestion("  兑现条件？  "));
  for (const request of [result.current.buildRequest(), result.current.buildRequestForTicker("002130")]) {
    expect(request).toMatchObject({research_question:"兑现条件？"});
    expect(request).not.toHaveProperty("holding");
  }
  expect(result.current).not.toHaveProperty("setMode");
});
it("enforces 400 Unicode code points for the question", async () => {
  const { result } = await mount();
  act(() => result.current.setResearchQuestion("😀".repeat(400)));
  expect(result.current.buildRequest()).not.toBeNull();
  act(() => result.current.setResearchQuestion("😀".repeat(401)));
  expect(result.current.buildRequest()).toBeNull();
});
it("refuses disabled native creation for both single and batch", async () => {
  const config = configResponse(); config.research_profiles = { evidence_v1: { supported: false, reason: "已关闭新建" } };
  const { result } = await mount(config);
  expect(result.current.validationError).toBe("已关闭新建");
  expect(result.current.buildRequest()).toBeNull();
  expect(result.current.buildRequestForTicker("600803")).toBeNull();
});

it("preserves a configured custom model and refuses placeholder IDs", async () => {
  const config = configResponse();
  config.defaults.quick_think_llm = "local-research-model";
  const {result} = await mount(config);
  expect(result.current.quick_model_selection).toBe("custom");
  expect(result.current.buildRequest()?.quick_think_llm).toBe("local-research-model");
  act(() => {result.current.setDeepThinkLlm("custom"); result.current.setDeepCustomModelId("");});
  expect(result.current.buildRequest()).toBeNull();
  act(() => result.current.setDeepCustomModelId("  local-synthesis-model  "));
  expect(result.current.buildRequestForTicker("600803")?.deep_think_llm).toBe("local-synthesis-model");
});

it("can configure a provider without preset models and clears custom IDs on a provider change", async () => {
  const config = configResponse();
  config.providers.push({id:"ollama", configured:true, requires_api_key:false, custom_model_allowed:true, models:{quick:[],deep:[]}});
  const {result} = await mount(config);
  act(() => result.current.setLlmProvider("ollama"));
  expect(result.current.quickOptions.map(m => m.id)).toEqual(["custom"]);
  expect(result.current.buildRequest()).toBeNull();
  act(() => {result.current.setQuickCustomModelId("local:research"); result.current.setDeepCustomModelId("local:research");});
  expect(result.current.buildRequest()?.llm_provider).toBe("ollama");
  act(() => result.current.setLlmProvider("openai"));
  expect(result.current.quick_custom_model_id).toBe("");
  expect(result.current.buildRequest()?.quick_think_llm).toBe("gpt-4o-mini");
});

it("keeps verification off by default even with an OpenRouter key and sends explicit opt-in", async () => {
  const {result} = await mount();
  expect(result.current.buildRequest()?.jev_verification_enabled).toBe(false);
  act(() => result.current.setJevVerificationEnabled(true));
  expect(result.current.validationError).toBe("启用 Jev 验证需要在 .env 中配置 OPENROUTER_API_KEY");
  expect(result.current.buildRequest()).toBeNull();
  const config = configResponse();
  config.configured_keys.openrouter = true;
  mockedGetConfig.mockResolvedValue(config);
  const enabled = await mount(config);
  expect(enabled.result.current.buildRequest()?.jev_verification_enabled).toBe(false);
  act(() => enabled.result.current.setJevVerificationEnabled(true));
  expect(enabled.result.current.buildRequest()).toMatchObject({
    jev_verification_enabled: true, jev_model: "perplexity/pplx-decider-flash-v1.3:free"});
  act(() => enabled.result.current.setJevVerificationEnabled(false));
  expect(enabled.result.current.buildRequest()?.jev_verification_enabled).toBe(false);
});

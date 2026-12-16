import { describe, expect, it } from "vitest";

import { explainModelError } from "@/lib/model-errors";

const MODEL = "openai/gpt-oss-120b";
const TPD =
  "Rate limit reached for model `openai/gpt-oss-120b` in organization `org_01abc` on tokens per day (TPD): " +
  "Limit 200000, Used 196395, Requested 5313. Please try again in 12m17.856s.";

describe("explainModelError", () => {
  it("names a spent daily quota and when it frees up", () => {
    const said = explainModelError(new Error(TPD), MODEL);
    expect(said).toContain("daily token limit for openai/gpt-oss-120b is used up");
    expect(said).toContain("in about 12m18s");
  });

  it("never passes the provider's text on: it carries an organisation id", () => {
    expect(explainModelError(new Error(TPD), MODEL)).not.toContain("org_");
    expect(explainModelError("anything else org_01abc", MODEL)).toBe(
      "The model call failed. The dashboard's server log has the details.",
    );
  });

  it("tells a passing rate limit from the daily one", () => {
    const said = explainModelError(new Error("429 rate limit reached, try again in 7.2s"), MODEL);
    expect(said).toBe("Groq is rate-limiting openai/gpt-oss-120b for the moment. It frees up again in about 7s. Try again shortly.");
  });

  it("says a request that is too large will not fit by waiting", () => {
    expect(explainModelError(new Error("413 Request too large"), MODEL)).toContain("Start a new question");
  });

  it("points at the key when it is missing or refused", () => {
    expect(explainModelError(new Error("401 Unauthorized"), MODEL)).toContain("GROQ_API_KEY");
  });

  it("reads the cause as well as the message", () => {
    const wrapped = new Error("stream failed", { cause: "tokens per day (TPD)" });
    expect(explainModelError(wrapped, MODEL)).toContain("daily token limit");
  });
});

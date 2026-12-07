import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { projectsApi } from "../../src/api/projects";

// Mock the auth module
vi.mock("../../src/api/auth", () => ({
  getToken: vi.fn(),
}));

// Mock the auth state module
vi.mock("../../src/state/auth", () => ({
  clearAuth: vi.fn(),
}));

import { getToken } from "../../src/api/auth";

describe("projectsApi.exportVersion", () => {
  const mockFetch = vi.fn();
  const originalFetch = global.fetch;

  beforeEach(() => {
    global.fetch = mockFetch;
    vi.mocked(getToken).mockResolvedValue("test-token");
  });

  afterEach(() => {
    global.fetch = originalFetch;
    vi.clearAllMocks();
  });

  it("fetches with Authorization header and returns blob", async () => {
    const mockBlob = new Blob(["turtle content"], { type: "text/turtle" });
    mockFetch.mockResolvedValue({
      ok: true,
      blob: () => Promise.resolve(mockBlob),
      headers: new Headers({ "Content-Disposition": 'attachment; filename="test.ttl"' }),
    });

    const result = await projectsApi.exportVersion("abc-123", "1.0", "ttl");

    expect(mockFetch).toHaveBeenCalledTimes(1);
    const [url, options] = mockFetch.mock.calls[0];
    expect(url).toBe("/api/projects/abc-123/versions/1.0/export?format=ttl");
    expect(options.headers?.Authorization).toBe("Bearer test-token");
    expect(result.blob).toBe(mockBlob);
    expect(result.filename).toBe("test.ttl");
  });
});

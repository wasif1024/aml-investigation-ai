import { describe, expect, it } from "vitest";
import {
  NO_FILTERS,
  filtersFromSearch,
  ownerLabel,
  queueSearch,
  rankedCounts,
  typologyLabel,
} from "./queue";

const parse = (query: string) => filtersFromSearch(new URLSearchParams(query));

describe("queue filters", () => {
  it("reads every filter from the URL", () => {
    expect(
      parse("state=In+review&owner=l1-a&typology=structuring&min_age_days=3&max_age_days=30&sort=newest"),
    ).toEqual({
      state: "In review",
      owner: "l1-a",
      unassigned: false,
      typology: "structuring",
      minAgeDays: 3,
      maxAgeDays: 30,
      sort: "newest",
    });
  });

  it("defaults to every case, oldest first", () => {
    expect(parse("")).toEqual(NO_FILTERS);
    expect(queueSearch(NO_FILTERS).toString()).toBe("");
  });

  it("drops values the API would refuse", () => {
    expect(
      parse("state=Escalated&typology=smurfing&min_age_days=-1&max_age_days=3651&sort=random&owner=%20%20"),
    ).toEqual(NO_FILTERS);
    expect(parse("min_age_days=1.5").minAgeDays).toBeUndefined();
    expect(parse("max_age_days=3650").maxAgeDays).toBe(3650);
    expect(parse(`owner=${"x".repeat(200)}`).owner).toHaveLength(128);
  });

  it("never sends an owner together with unassigned", () => {
    const filters = parse("owner=l1-a&unassigned=true");
    expect(filters.owner).toBeUndefined();
    expect(queueSearch(filters).toString()).toBe("unassigned=true");
    expect(queueSearch({ ...NO_FILTERS, owner: "l1-a", unassigned: true }).toString()).toBe(
      "unassigned=true",
    );
  });

  it("round-trips through the URL using the API's parameter names", () => {
    const query =
      "state=MLRO+review&owner=l1-a&typology=funnel_account&min_age_days=0&max_age_days=7&sort=newest";
    expect(queueSearch(parse(query)).toString()).toBe(query);
  });
});

describe("count panels", () => {
  it("sorts by count, then by name", () => {
    expect(rankedCounts({ b: 1, a: 1, c: 4 })).toEqual([
      ["c", 4],
      ["a", 1],
      ["b", 1],
    ]);
  });

  it("labels typologies in plain words", () => {
    expect(typologyLabel("rapid_pass_through")).toBe("Rapid pass through");
  });
});

describe("owner labels", () => {
  it("names the unassigned bucket and leaves user IDs as they are", () => {
    expect(ownerLabel("unassigned")).toBe("Unassigned");
    expect(ownerLabel("l1-a")).toBe("l1-a");
  });
});

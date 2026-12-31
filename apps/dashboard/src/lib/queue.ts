// UI-01: the queue filters, kept in the page URL and sent to GET /api/cases unchanged.
import vocabulary from "./vocabulary.json";

export const CASE_STATES: readonly string[] = vocabulary.caseStates;
export const TYPOLOGIES: readonly string[] = vocabulary.typologies;
export const MAX_AGE_DAYS = vocabulary.maxAgeDays;
export const MAX_OWNER_LENGTH = vocabulary.maxOwnerLength;

export type Sort = "oldest" | "newest";

export interface QueueFilters {
  state?: string;
  owner?: string;
  unassigned: boolean;
  typology?: string;
  minAgeDays?: number;
  maxAgeDays?: number;
  sort: Sort;
}

export interface QueueCase {
  case_id: string;
  state: string;
  owner: string | null;
  typologies: string[];
  opened_at: string | null;
  age_days: number | null;
  alert_count: number;
  manual_work: boolean;
}

export interface QueueResponse {
  total: number;
  counts: {
    state: Record<string, number>;
    typology: Record<string, number>;
    owner: Record<string, number>;
  };
  cases: QueueCase[];
}

export const NO_FILTERS: QueueFilters = { unassigned: false, sort: "oldest" };

function days(value: string | null): number | undefined {
  if (value === null || !/^\d{1,4}$/.test(value)) return undefined;
  const parsed = Number(value);
  return parsed <= MAX_AGE_DAYS ? parsed : undefined;
}

/** Read filters from a URL, dropping any value the API would refuse. */
export function filtersFromSearch(params: URLSearchParams): QueueFilters {
  const state = params.get("state") ?? "";
  const typology = params.get("typology") ?? "";
  const owner = (params.get("owner") ?? "").trim().slice(0, MAX_OWNER_LENGTH);
  const unassigned = params.get("unassigned") === "true";
  return {
    state: CASE_STATES.includes(state) ? state : undefined,
    typology: TYPOLOGIES.includes(typology) ? typology : undefined,
    // The API takes an owner or unassigned, not both; unassigned wins.
    owner: owner && !unassigned ? owner : undefined,
    unassigned,
    minAgeDays: days(params.get("min_age_days")),
    maxAgeDays: days(params.get("max_age_days")),
    sort: params.get("sort") === "newest" ? "newest" : "oldest",
  };
}

/** The query string for both the page URL and GET /api/cases; defaults are left out. */
export function queueSearch(filters: QueueFilters): URLSearchParams {
  const params = new URLSearchParams();
  if (filters.state) params.set("state", filters.state);
  if (filters.unassigned) params.set("unassigned", "true");
  else if (filters.owner) params.set("owner", filters.owner);
  if (filters.typology) params.set("typology", filters.typology);
  if (filters.minAgeDays !== undefined) params.set("min_age_days", String(filters.minAgeDays));
  if (filters.maxAgeDays !== undefined) params.set("max_age_days", String(filters.maxAgeDays));
  if (filters.sort !== "oldest") params.set("sort", filters.sort);
  return params;
}

/** Counts sorted by size, then name, for the summary panels. */
export function rankedCounts(counts: Record<string, number>): [string, number][] {
  return Object.entries(counts).sort(([a, x], [b, y]) => y - x || a.localeCompare(b));
}

export function ownerLabel(owner: string): string {
  return owner === "unassigned" ? "Unassigned" : owner;
}

export function typologyLabel(typology: string): string {
  const words = typology.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { beginLogin, clearSession, currentSession, logout, tokenProfile } from "../lib/auth";
import {
  CASE_STATES,
  MAX_AGE_DAYS,
  MAX_OWNER_LENGTH,
  NO_FILTERS,
  type QueueFilters,
  type QueueResponse,
  TYPOLOGIES,
  filtersFromSearch,
  ownerLabel,
  queueSearch,
  rankedCounts,
  typologyLabel,
} from "../lib/queue";

interface Account {
  who: string;
  roles: string[];
}

type Load =
  | { status: "loading" }
  | { status: "signed-out" }
  | { status: "error"; message: string; account?: Account }
  | { status: "ready"; data: QueueResponse; elapsedMs: number; account: Account };

async function detail(response: Response): Promise<string> {
  try {
    const body = await response.json();
    if (typeof body?.detail === "string") return body.detail;
  } catch {
    // Fall through to the status text.
  }
  return `The queue could not be loaded (${response.status})`;
}

export function QueuePage() {
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const query = search.toString();
  const filters = useMemo(() => filtersFromSearch(new URLSearchParams(query)), [query]);
  const apiQuery = queueSearch(filters).toString();
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const navigate = useCallback(
    (next: QueueFilters) => {
      const qs = queueSearch(next).toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname);
    },
    [pathname, router],
  );

  useEffect(() => {
    let cancelled = false;
    const started = performance.now();
    setLoad({ status: "loading" });
    (async () => {
      const session = await currentSession();
      if (!session) return { status: "signed-out" } as const;
      const response = await fetch(`/api/cases${apiQuery ? `?${apiQuery}` : ""}`, {
        headers: { authorization: `Bearer ${session.accessToken}` },
        cache: "no-store",
      });
      if (response.status === 401) {
        clearSession();
        return { status: "signed-out" } as const;
      }
      const profile = tokenProfile(session.accessToken);
      const account = { who: profile?.name ?? "Signed in", roles: profile?.roles ?? [] };
      if (!response.ok) {
        return { status: "error", message: await detail(response), account } as const;
      }
      const data = (await response.json()) as QueueResponse;
      return {
        status: "ready",
        data,
        elapsedMs: Math.round(performance.now() - started),
        account,
      } as const;
    })()
      .then((next) => !cancelled && setLoad(next))
      .catch(
        (reason: unknown) =>
          !cancelled &&
          setLoad({
            status: "error",
            message: reason instanceof Error ? reason.message : String(reason),
          }),
      );
    return () => {
      cancelled = true;
    };
  }, [apiQuery]);

  const signIn = () => beginLogin(query ? `${pathname}?${query}` : pathname);
  const account = load.status === "ready" || load.status === "error" ? load.account : undefined;

  return (
    <main className="page">
      <header className="masthead">
        <div>
          <h1>Case queue</h1>
          <p className="muted">Alerts grouped into cases, filtered by state, owner, typology and age.</p>
        </div>
        {account ? (
          <div className="who">
            <span>
              {account.who}
              {account.roles.length ? ` · ${account.roles.join(", ")}` : " · no SRS role"}
            </span>
            <button type="button" className="link" onClick={logout}>
              Sign out
            </button>
          </div>
        ) : null}
      </header>

      {load.status === "signed-out" ? (
        <div className="notice">
          <p>Sign in with your investigator account to see the queue.</p>
          <button type="button" onClick={signIn}>
            Sign in
          </button>
        </div>
      ) : (
        <>
          <Filters key={query} filters={filters} onApply={navigate} />
          {load.status === "loading" ? <p aria-live="polite">Loading the queue…</p> : null}
          {load.status === "error" ? (
            <div role="alert" className="notice error">
              <p>{load.message}</p>
            </div>
          ) : null}
          {load.status === "ready" ? (
            <Results data={load.data} elapsedMs={load.elapsedMs} filters={filters} onApply={navigate} />
          ) : null}
        </>
      )}
    </main>
  );
}

function optionalDays(value: FormDataEntryValue | null): number | undefined {
  const text = typeof value === "string" ? value.trim() : "";
  return text === "" ? undefined : Number(text);
}

function Filters({ filters, onApply }: { filters: QueueFilters; onApply: (next: QueueFilters) => void }) {
  const [unassigned, setUnassigned] = useState(filters.unassigned);

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => {
      const value = form.get(name);
      return typeof value === "string" && value.trim() ? value.trim() : undefined;
    };
    onApply({
      state: text("state"),
      owner: unassigned ? undefined : text("owner"),
      unassigned,
      typology: text("typology"),
      minAgeDays: optionalDays(form.get("min_age_days")),
      maxAgeDays: optionalDays(form.get("max_age_days")),
      sort: form.get("sort") === "newest" ? "newest" : "oldest",
    });
  };

  return (
    <form className="filters" onSubmit={submit} aria-label="Queue filters">
      <label>
        State
        <select name="state" defaultValue={filters.state ?? ""}>
          <option value="">Any state</option>
          {CASE_STATES.map((state) => (
            <option key={state} value={state}>
              {state}
            </option>
          ))}
        </select>
      </label>
      <label>
        Typology
        <select name="typology" defaultValue={filters.typology ?? ""}>
          <option value="">Any typology</option>
          {TYPOLOGIES.map((typology) => (
            <option key={typology} value={typology}>
              {typologyLabel(typology)}
            </option>
          ))}
        </select>
      </label>
      <label>
        Owner
        <input
          name="owner"
          defaultValue={filters.owner ?? ""}
          maxLength={MAX_OWNER_LENGTH}
          disabled={unassigned}
          placeholder="User ID"
        />
      </label>
      <label className="check">
        <input
          type="checkbox"
          checked={unassigned}
          onChange={(event) => setUnassigned(event.target.checked)}
        />
        Unassigned only
      </label>
      <label>
        Min age (days)
        <input
          name="min_age_days"
          type="number"
          min={0}
          max={MAX_AGE_DAYS}
          defaultValue={filters.minAgeDays ?? ""}
        />
      </label>
      <label>
        Max age (days)
        <input
          name="max_age_days"
          type="number"
          min={0}
          max={MAX_AGE_DAYS}
          defaultValue={filters.maxAgeDays ?? ""}
        />
      </label>
      <label>
        Sort
        <select name="sort" defaultValue={filters.sort}>
          <option value="oldest">Oldest first</option>
          <option value="newest">Newest first</option>
        </select>
      </label>
      <div className="actions">
        <button type="submit">Apply</button>
        <button type="button" className="secondary" onClick={() => onApply(NO_FILTERS)}>
          Clear
        </button>
      </div>
    </form>
  );
}

function CountPanel({
  title,
  counts,
  label = (name) => name,
  onPick,
}: {
  title: string;
  counts: Record<string, number>;
  label?: (name: string) => string;
  onPick?: (name: string) => void;
}) {
  const rows = rankedCounts(counts);
  return (
    <section className="panel" aria-label={`Cases by ${title.toLowerCase()}`}>
      <h2>By {title.toLowerCase()}</h2>
      {rows.length ? (
        <ul>
          {rows.map(([name, count]) => (
            <li key={name}>
              {onPick ? (
                <button type="button" className="link" onClick={() => onPick(name)}>
                  {label(name)}
                </button>
              ) : (
                <span>{label(name)}</span>
              )}
              <span className="count">{count}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">None</p>
      )}
    </section>
  );
}

function Results({
  data,
  elapsedMs,
  filters,
  onApply,
}: {
  data: QueueResponse;
  elapsedMs: number;
  filters: QueueFilters;
  onApply: (next: QueueFilters) => void;
}) {
  return (
    <>
      <p className="summary" aria-live="polite">
        <strong>{data.total}</strong> {data.total === 1 ? "case matches" : "cases match"} · loaded in{" "}
        {elapsedMs} ms
      </p>
      <div className="panels">
        <CountPanel
          title="State"
          counts={data.counts.state}
          onPick={(state) => onApply({ ...filters, state })}
        />
        <CountPanel
          title="Typology"
          counts={data.counts.typology}
          label={typologyLabel}
          onPick={(typology) => onApply({ ...filters, typology })}
        />
        <CountPanel
          title="Owner"
          counts={data.counts.owner}
          label={ownerLabel}
          onPick={(owner) =>
            onApply(
              owner === "unassigned"
                ? { ...filters, owner: undefined, unassigned: true }
                : { ...filters, owner, unassigned: false },
            )
          }
        />
      </div>
      {data.cases.length ? (
        <table>
          <caption className="sr-only">Matching cases</caption>
          <thead>
            <tr>
              <th scope="col">Case</th>
              <th scope="col">State</th>
              <th scope="col">Owner</th>
              <th scope="col">Typologies</th>
              <th scope="col" className="number">
                Age (days)
              </th>
              <th scope="col" className="number">
                Alerts
              </th>
            </tr>
          </thead>
          <tbody>
            {data.cases.map((item) => (
              <tr key={item.case_id}>
                <th scope="row">
                  <code>{item.case_id}</code>
                  {item.manual_work ? <span className="badge">Manual work</span> : null}
                </th>
                <td>{item.state}</td>
                <td>{item.owner ?? <span className="muted">Unassigned</span>}</td>
                <td>{item.typologies.map(typologyLabel).join(", ") || "—"}</td>
                <td className="number">{item.age_days ?? "—"}</td>
                <td className="number">{item.alert_count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="notice">No cases match these filters.</p>
      )}
    </>
  );
}

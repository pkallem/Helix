import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, invalidate, post, useAction, useApi } from "../api";
import { CMD } from "../commands";
import { Async, Choice, Empty, Prose, Section, Time, plural, words } from "../components";
import { Mark } from "../epistemics";
import { href } from "../router";
import type { AdoptedOrder, AdoptedSchedule, SchedulePlan, ScheduledTask, Transaction } from "../types";
import { State } from "./Transactions";

type Policy = "adaptive" | "optimistic" | "sequential";
const MODE: Record<string, string> = {
  optimistic: "Runs freely, checked at the end", coordinated: "Runs alongside others with a known overlap", sequenced: "Waits for another to finish",
};

export function byWave(tasks: ScheduledTask[]): [number, ScheduledTask[]][] {
  const m = new Map<number, ScheduledTask[]>();
  for (const t of tasks) m.set(t.wave, [...(m.get(t.wave) ?? []), t]);
  return [...m].sort((a, b) => a[0] - b[0]);
}

/** What adopting a plan fixes: which transaction waits for which. */
export const orderOf = (p: { tasks: Pick<ScheduledTask, "tx_id" | "wait_for">[] }) => JSON.stringify(p.tasks.map((t) => [t.tx_id, [...t.wait_for].sort()] as const).sort((a, b) => (a[0] < b[0] ? -1 : 1)));

const REFUSED: Record<number, string> = {
  400: "This order cannot be adopted.", 404: "A transaction in this plan no longer exists.", 409: "The order was not adopted.",
};

/** The order in force, as the server keeps it. It outlives this page and may have been adopted elsewhere. */
function Adopted({ orders, order, title }: { orders: AdoptedOrder[]; order: string; title: (id: string) => string }) {
  const link = (id: string) => <a href={href("transactions", id)}>{title(id)}</a>;
  const waits = orders.filter((o) => o.wait_for.length), free = orders.filter((o) => !o.wait_for.length);
  const same = orderOf({ tasks: orders }) === order;
  return (
    <Section title="Adopted order" count={orders.length} aside={<b>{same ? "Same as the plan below" : "Not the plan below"}</b>}>
      <p className="dim">{same ? "Where one waits for another it overlaps with, the one that waits is told what to adapt." : "The plan below changes nothing. This order holds until you adopt another."} No agent is started or stopped.</p>
      <ul className="rows">
        {waits.map((o) => <li key={o.tx_id}><span>{link(o.tx_id)} waits for {o.wait_for.map((x, i) => <span key={x}>{i > 0 && ", "}{link(x)}</span>)}</span><When o={o} /></li>)}
        {free.map((o) => <li key={o.tx_id}><span>{link(o.tx_id)} waits for nothing</span><When o={o} /></li>)}
      </ul>
    </Section>
  );
}
const When = ({ o }: { o: AdoptedOrder }) => <span className="dim">{o.adopted_at === null ? "time not recorded" : <>adopted <Time ts={o.adopted_at} /></>}</span>;

function Adopt({ plan, stale, title }: { plan: SchedulePlan; stale: boolean; title: (id: string) => string }) {
  const adopted = useApi<AdoptedSchedule>("/schedule/adopted");
  const adopt = useAction((p: SchedulePlan) => post<SchedulePlan>("/schedule/adopt", p));
  const { reset } = adopt;
  const order = orderOf(plan);
  const e = adopt.error, status = e instanceof ApiError ? e.status : 0;
  // A refusal is about the plan that was sent. The page often has a newer one by the time it is read.
  const replaced = !!adopt.variables && orderOf(adopt.variables) !== order;
  return (
    <div className="adopt">
      <div className="line">
        <button type="button" className="btn" disabled={stale || adopt.isPending || !plan.tasks.length} onClick={() => adopt.mutate(plan)}>{adopt.isPending ? "Adopting" : "Adopt this order"}</button>
        <p className="dim">A plan changes nothing until it is adopted. Adopting decides which agent is told to adapt where two overlap.{!plan.tasks.some((t) => t.wait_for.length) && " In this plan nothing waits, so adopting it fixes no order."}</p>
      </div>
      {e && <div className="banner partial" role="alert"><span><b>{replaced ? "The earlier order was refused." : REFUSED[status] ?? "The order was not adopted."}</b> <Prose>{e.message}</Prose>{replaced && <><br />The plan shown now is a new one, and it is not adopted.</>}</span>
        {status in REFUSED && !replaced && <button type="button" className="btn" onClick={() => { reset(); void invalidate("/transactions", "/schedule"); }}>Make a new plan</button>}</div>}
      {adopted.error && <p className="banner" role="alert">The adopted order could not be read, so whether one is in force is unknown here. {adopted.error.message}</p>}
      {adopted.data && adopted.data.orders.length > 0 && <Adopted orders={adopted.data.orders} order={order} title={title} />}
    </div>
  );
}

export function ScheduleView() {
  const txs = useApi<Transaction[]>("/transactions");
  const [policy, setPolicy] = useState<Policy>("adaptive");
  const [max, setMax] = useState(4);
  const open = (txs.data ?? []).filter((t) => !["committed", "aborted"].includes(t.state));
  const plan = useQuery<SchedulePlan, Error>({
    queryKey: ["/schedule", { policy, max }], enabled: open.length > 0, placeholderData: (p) => p,
    queryFn: () => post<SchedulePlan>("/schedule", { max_parallel: max, policy }),
  });
  const get = (id: string) => txs.data?.find((t) => t.id === id);
  return (
    <Async q={txs} what="transactions">{() => !open.length
      ? <Empty title="Nothing to schedule" command={CMD.register}>The plan orders open transactions into waves that can run in parallel. There are no open transactions.</Empty>
      : (
        <div className="page">
          <header className="title"><h1>Schedule</h1></header>
          <div className="tools flat">
            <Choice label="Policy" value={policy} onChange={setPolicy} options={[["adaptive", "Adaptive"], ["optimistic", "Optimistic"], ["sequential", "Sequential"]]} />
            <label>At most <select value={max} onChange={(e) => setMax(Number(e.target.value))}>{[1, 2, 3, 4, 6, 8].map((n) => <option key={n}>{n}</option>)}</select> in parallel</label>
          </div>
          <Async q={plan} what="plan">{(p) => {
            const waves = byWave(p.tasks);
            const longest = Math.max(p.est_sequential, p.est_makespan, 1e-9);
            return (
              <div className={`flow${plan.isPlaceholderData ? " stale" : ""}`}>
                <p className="lead">{plural(p.tasks.length, "transaction")} in {plural(p.waves || waves.length, "wave")}, at most {p.max_parallel} at a time.</p>
                <Adopt plan={p} stale={plan.isPlaceholderData} title={(id) => get(id)?.title ?? id} />
                {!p.tasks.length && <p className="dim">The planner returned no tasks.</p>}
                <ol className="waves" tabIndex={0} aria-label="Waves in order">{waves.map(([w, ts], i) => (
                  <li key={w}><h3>Wave {i + 1}<span className="count">{ts.length}</span></h3>
                    <ul>{ts.map((t) => {
                      const tx = get(t.tx_id);
                      return (
                        <li key={t.tx_id} className={`task m-${t.mode}`}>
                          <a href={href("transactions", t.tx_id)}>{tx?.title ?? t.tx_id}</a>
                          <p className="who">{tx?.agent_id}{tx && <State tx={tx} />}</p>
                          <p title={MODE[t.mode]}><b>{words(t.mode)}</b></p>
                          {t.wait_for.length > 0 && <p>Waits for {t.wait_for.map((x, j) => <span key={x}>{j > 0 && ", "}<a href={href("transactions", x)}>{get(x)?.title ?? x}</a></span>)}</p>}
                          {t.reason && <p className="dim"><Prose>{t.reason}</Prose></p>}
                        </li>
                      );
                    })}</ul></li>
                ))}</ol>
                {(p.est_makespan > 0 || p.est_sequential > 0) && (
                  <Section title="Estimated length" aside={<Mark level="inferred">Model estimate, not a measured time</Mark>}>
                    <table className="table lengths"><tbody>{([["This plan", p.est_makespan], ["One after another", p.est_sequential]] as const).map(([k, v]) => (
                      <tr key={k}><th scope="row">{k}</th><td><span className="contrib"><span className="bar"><i style={{ width: `${(v / longest) * 100}%` }} /></span><span className="num">{v.toFixed(1)}</span></span></td></tr>
                    ))}</tbody></table>
                  </Section>
                )}
                {p.notes.length > 0 && <Section title="Notes" count={p.notes.length}><ul className="clauses">{p.notes.map((n, i) => <li key={i}><Prose>{n}</Prose></li>)}</ul></Section>}
              </div>
            );
          }}</Async>
        </div>
      )}</Async>
  );
}

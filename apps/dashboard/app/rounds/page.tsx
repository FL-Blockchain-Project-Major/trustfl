import { CheckCircle2, Layers, ShieldCheck } from 'lucide-react';
import { fetchAPI } from '../../libs/api';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type ApiRecord = Record<string, any>;

export default async function RoundsPage() {
  let federations: ApiRecord[] = [];
  let rounds: ApiRecord[] = [];
  let updates: ApiRecord[] = [];
  let bctx: ApiRecord[] = [];
  const proofsByRoundClient: Record<string, ApiRecord> = {};

  try {
    federations = await fetchAPI('/federations/');
    if (federations.length > 0) {
      const fedId = federations[0].id;
      rounds = await fetchAPI(`/rounds/federation/${fedId}`);

      updates = await fetchAPI(`/updates/federation/${fedId}`);

      await Promise.all(
        rounds
          .filter((r) => Boolean(r.merkle_root))
          .flatMap((r) =>
            updates
              .filter((u) => u.round_id === r.id)
              .map(async (u) => {
                const proof = await fetchAPI(`/rounds/${r.id}/updates/${u.client_id}/proof`).catch(() => null);
                if (proof) {
                  proofsByRoundClient[`${r.id}:${u.client_id}`] = proof;
                }
              })
          )
      );

      bctx = await fetchAPI('/blockchain/transactions/public').catch((err) => {
        console.error('Transactions unavailable:', err);
        return [];
      });
    }
  } catch (err) {
    console.error('Error fetching rounds page data:', err);
  }

  const committedRounds = rounds.filter((r) => Boolean(r.merkle_root)).length;
  const confirmedTxCount = rounds.filter((r) =>
    bctx.some((tx) => tx.entity_id === r.id && tx.status === 'CONFIRMED')
  ).length;

  return (
    <div className="console-shell">
      <header className="console-header">
        <div>
          <p className="eyebrow">FEDERATION</p>
          <h2 className="page-title">Rounds</h2>
          <p className="muted">
            Participating clients, Merkle commitments, and ledger transactions.
          </p>
        </div>
      </header>

      <section className="metrics-grid-3" aria-label="Rounds summary">
        <div className="metric-card tone-blue">
          <div className="metric-icon">
            <Layers size={18} aria-hidden="true" />
          </div>
          <div>
            <span>Total</span>
            <strong>{rounds.length}</strong>
            <small>{federations[0]?.name || federations[0]?.id || 'No active federation'}</small>
          </div>
        </div>
        <div className="metric-card tone-green">
          <div className="metric-icon">
            <ShieldCheck size={18} aria-hidden="true" />
          </div>
          <div>
            <span>Merkle committed</span>
            <strong>{committedRounds}/{rounds.length}</strong>
            <small>With committed root</small>
          </div>
        </div>
        <div className="metric-card tone-cyan">
          <div className="metric-icon">
            <CheckCircle2 size={18} aria-hidden="true" />
          </div>
          <div>
            <span>Ledger confirmed</span>
            <strong>{confirmedTxCount}/{rounds.length}</strong>
            <small>Confirmed on-chain</small>
          </div>
        </div>
      </section>

      <section className="panel">
        <div className="table-wrap">
          <table className="console-table">
            <thead>
              <tr>
                <th scope="col">Round ID</th>
                <th scope="col">Participating Clients</th>
                <th scope="col">Aggregation Status</th>
                <th scope="col">Model Version</th>
                <th scope="col">Merkle Root</th>
                <th scope="col">Transaction Info</th>
              </tr>
            </thead>
            <tbody>
              {rounds.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-12 text-center text-[#64748b]">
                    No rounds found.
                  </td>
                </tr>
              ) : (
                rounds.map((r) => {
                  const roundUpdates = updates.filter((u) => u.round_id === r.id);
                  const participatingClients = new Set(roundUpdates.map((u) => u.client_id)).size;
                  const roundTx = bctx.find((tx) => tx.entity_id === r.id);
                  const normalizedStatus = String(r.status || '').toUpperCase();
                  const statusTone = ['ACTIVE', 'VERIFIED', 'AGGREGATED', 'CONFIRMED', 'COMPLETED'].includes(normalizedStatus)
                    ? 'status status-good'
                    : ['FAILED', 'REJECTED'].includes(normalizedStatus)
                      ? 'status status-bad'
                      : 'status status-warn';

                  return (
                    <tr key={r.id}>
                      <td className="mono font-medium text-[#10233f]" title={String(r.id)}>
                        {r.id}
                      </td>
                      <td>
                        <span className="font-semibold text-[#10233f]">{participatingClients}</span>
                      </td>
                      <td>
                        <span className={statusTone}>{r.status}</span>
                      </td>
                      <td>{r.model_version || 'Initial'}</td>
                      <td className="mono text-xs">
                        {r.merkle_root ? (
                          <div className="space-y-1.5 py-0.5">
                            <span title={r.merkle_root} className="inline-block font-semibold text-[#087443]">
                              {r.merkle_root.slice(0, 12)}... (Committed)
                            </span>
                            {roundUpdates.map((u) => {
                              const proof = proofsByRoundClient[`${r.id}:${u.client_id}`];
                              if (!proof) return null;
                              return (
                                <div key={u.id} className="flex items-center gap-1.5 text-[11px]">
                                  <span className="max-w-[140px] truncate text-[#64748b]" title={u.client_id}>
                                    {u.client_id}:
                                  </span>
                                  <span className={proof.verified ? 'status status-good' : 'status status-bad'}>
                                    {proof.verified ? 'Verified' : 'Unverified'}
                                  </span>
                                </div>
                              );
                            })}
                          </div>
                        ) : (
                          <span className="text-[#94a3b8]">Pending</span>
                        )}
                      </td>
                      <td>
                        {roundTx ? (
                          <div className="flex flex-col items-start gap-1">
                            <span
                              className="mono text-xs text-[#43566e]"
                              title={roundTx.tx_hash || undefined}
                            >
                              {roundTx.tx_hash ? `${roundTx.tx_hash.substring(0, 10)}...` : 'Pending'}
                            </span>
                            <span
                              className={
                                roundTx.status === 'CONFIRMED'
                                  ? 'status status-good'
                                  : roundTx.status === 'FAILED'
                                    ? 'status status-bad'
                                    : 'status status-warn'
                              }
                            >
                              {roundTx.status}
                            </span>
                          </div>
                        ) : (
                          <span className="text-[#94a3b8]">None</span>
                        )}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

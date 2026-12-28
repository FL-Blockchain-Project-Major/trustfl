import { fetchAPI } from '../../libs/api';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type ApiRecord = Record<string, any>;

export default async function AuditTrailPage() {
  let federations: ApiRecord[] = [];
  let rounds: ApiRecord[] = [];
  let txs: ApiRecord[] = [];

  try {
    federations = await fetchAPI('/federations/?limit=50');
    if (federations.length > 0) {
      rounds = await fetchAPI(`/rounds/federation/${federations[0].id}`);
    }
    txs = await fetchAPI('/blockchain/transactions/public?limit=50').catch(() => []);
  } catch (err) {
    console.error('Error loading audit trail:', err);
  }

  return (
    <div className="space-y-6">
      <h2 className="text-2xl font-bold">Audit Trail</h2>

      <section className="bg-white rounded shadow overflow-hidden overflow-x-auto">
        <div className="px-6 py-4 border-b">
          <h3 className="text-lg font-semibold">Round Merkle Commitments</h3>
        </div>
        <table className="min-w-full text-left text-sm whitespace-nowrap">
          <thead className="bg-gray-100 text-gray-600">
            <tr>
              <th className="px-6 py-3 font-medium">Round ID</th>
              <th className="px-6 py-3 font-medium">Status</th>
              <th className="px-6 py-3 font-medium">Merkle Root</th>
              <th className="px-6 py-3 font-medium">Leaves</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {rounds.length === 0 ? (
              <tr>
                <td colSpan={4} className="px-6 py-4 text-center text-gray-500">
                  No rounds found.
                </td>
              </tr>
            ) : (
              rounds.map((r) => (
                <tr key={r.id}>
                  <td className="px-6 py-4 font-mono">{r.id}</td>
                  <td className="px-6 py-4">{r.status}</td>
                  <td className="px-6 py-4 font-mono text-xs">{r.merkle_root || 'Pending'}</td>
                  <td className="px-6 py-4">{Array.isArray(r.merkle_leaves) ? r.merkle_leaves.length : 0}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </section>

      <section className="bg-white rounded shadow overflow-hidden overflow-x-auto">
        <div className="px-6 py-4 border-b">
          <h3 className="text-lg font-semibold">Public Blockchain Transactions</h3>
        </div>
        <table className="min-w-full text-left text-sm whitespace-nowrap">
          <thead className="bg-gray-100 text-gray-600">
            <tr>
              <th className="px-6 py-3 font-medium">Contract</th>
              <th className="px-6 py-3 font-medium">Function</th>
              <th className="px-6 py-3 font-medium">Status</th>
              <th className="px-6 py-3 font-medium">Tx Hash</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {txs.length === 0 ? (
              <tr>
                <td colSpan={4} className="px-6 py-4 text-center text-gray-500">
                  No transactions found.
                </td>
              </tr>
            ) : (
              txs.map((tx) => (
                <tr key={tx.id}>
                  <td className="px-6 py-4">{tx.contract_name}</td>
                  <td className="px-6 py-4 font-mono">{tx.function_name}</td>
                  <td className="px-6 py-4">{tx.status}</td>
                  <td className="px-6 py-4 font-mono text-xs">{tx.tx_hash || 'Pending'}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </section>
    </div>
  );
}

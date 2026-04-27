import { useEffect, useState, useCallback } from "react";
import { useParams, Link } from "react-router-dom";
import { getDashboard } from "../api/client";
import BalanceCard from "../components/BalanceCard";
import PayoutForm from "../components/PayoutForm";
import PayoutHistory from "../components/PayoutHistory";
import LedgerTable from "../components/LedgerTable";

const POLL_INTERVAL_MS = 5000;

export default function Dashboard() {
  const { merchantId } = useParams();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const load = useCallback(() => {
    getDashboard(merchantId)
      .then((r) => {
        setData(r.data);
        setError(null);
      })
      .catch(() => setError("Failed to load dashboard data."))
      .finally(() => setLoading(false));
  }, [merchantId]);

  useEffect(() => {
    load();
    const timer = setInterval(load, POLL_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [load]);

  if (loading && !data)
    return (
      <div className="flex items-center justify-center min-h-screen">
        <span className="text-gray-400">Loading…</span>
      </div>
    );

  if (error && !data)
    return (
      <div className="flex items-center justify-center min-h-screen">
        <p className="text-red-500">{error}</p>
      </div>
    );

  const { merchant, available_balance_paise, held_balance_paise, recent_entries, recent_payouts } =
    data;

  return (
    <div className="max-w-4xl mx-auto p-6 space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <Link to="/" className="text-sm text-brand-600 hover:underline mb-1 inline-block">
            ← All merchants
          </Link>
          <h1 className="text-2xl font-bold text-gray-900">{merchant.name}</h1>
          <p className="text-sm text-gray-400">{merchant.email}</p>
        </div>
        <div className="text-xs text-gray-300">Auto-refreshes every 5s</div>
      </div>

      {/* Balance */}
      <BalanceCard available={available_balance_paise} held={held_balance_paise} />

      {/* Payout Form */}
      {merchant.bank_accounts?.length > 0 ? (
        <PayoutForm
          merchantId={merchant.id}
          bankAccounts={merchant.bank_accounts}
          onSuccess={load}
        />
      ) : (
        <p className="text-sm text-amber-600 bg-amber-50 border border-amber-200 rounded-xl p-4">
          No bank accounts configured for this merchant.
        </p>
      )}

      {/* Payout history */}
      <PayoutHistory payouts={recent_payouts} />

      {/* Ledger */}
      <LedgerTable entries={recent_entries} />
    </div>
  );
}

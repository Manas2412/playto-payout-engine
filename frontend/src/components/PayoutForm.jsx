import { useState } from "react";
import { v4 as uuidv4 } from "uuid";
import { createPayout } from "../api/client";

export default function PayoutForm({ merchantId, bankAccounts, onSuccess }) {
  const [amountRupees, setAmountRupees] = useState("");
  const [bankAccountId, setBankAccountId] = useState(bankAccounts[0]?.id ?? "");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [lastKey, setLastKey] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError(null);

    const paise = Math.round(parseFloat(amountRupees) * 100);
    if (!paise || paise <= 0) {
      setError("Enter a valid amount.");
      return;
    }

    // Generate a fresh UUID for each submit (reuse last key button resubmits with same key)
    const key = lastKey ?? uuidv4();
    setLastKey(key);
    setLoading(true);

    try {
      await createPayout(merchantId, { amount_paise: paise, bank_account_id: Number(bankAccountId) }, key);
      setAmountRupees("");
      setLastKey(null);
      onSuccess();
    } catch (err) {
      const msg = err.response?.data?.error || "Payout request failed.";
      setError(msg);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="bg-white rounded-2xl border border-gray-100 shadow-sm p-6">
      <h2 className="text-lg font-semibold text-gray-900 mb-4">Request Payout</h2>
      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Amount (₹)</label>
          <input
            type="number"
            min="1"
            step="0.01"
            value={amountRupees}
            onChange={(e) => setAmountRupees(e.target.value)}
            placeholder="e.g. 500.00"
            className="w-full border border-gray-200 rounded-lg px-4 py-2.5 focus:outline-none focus:ring-2 focus:ring-brand-500"
            required
          />
        </div>
        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Bank Account</label>
          <select
            value={bankAccountId}
            onChange={(e) => setBankAccountId(e.target.value)}
            className="w-full border border-gray-200 rounded-lg px-4 py-2.5 focus:outline-none focus:ring-2 focus:ring-brand-500"
          >
            {bankAccounts.map((ba) => (
              <option key={ba.id} value={ba.id}>
                {ba.account_holder_name} — {ba.account_number} ({ba.ifsc_code})
              </option>
            ))}
          </select>
        </div>
        {error && (
          <p className="text-sm text-red-600 bg-red-50 border border-red-200 rounded-lg px-4 py-2">
            {error}
          </p>
        )}
        <button
          type="submit"
          disabled={loading}
          className="w-full bg-brand-600 hover:bg-brand-700 text-white font-semibold py-2.5 rounded-lg transition-colors disabled:opacity-50"
        >
          {loading ? "Submitting…" : "Request Payout"}
        </button>
      </form>
    </div>
  );
}

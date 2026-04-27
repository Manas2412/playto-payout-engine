import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getMerchants } from "../api/client";

export default function MerchantSelect() {
  const [merchants, setMerchants] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const navigate = useNavigate();

  useEffect(() => {
    getMerchants()
      .then((r) => setMerchants(r.data))
      .catch(() => setError("Could not load merchants. Is the backend running?"))
      .finally(() => setLoading(false));
  }, []);

  if (loading)
    return (
      <div className="flex items-center justify-center min-h-screen">
        <span className="text-gray-500">Loading merchants…</span>
      </div>
    );

  if (error)
    return (
      <div className="flex items-center justify-center min-h-screen">
        <p className="text-red-500">{error}</p>
      </div>
    );

  return (
    <div className="flex flex-col items-center justify-center min-h-screen p-6">
      <div className="w-full max-w-md">
        <h1 className="text-3xl font-bold text-gray-900 mb-2">Playto Pay</h1>
        <p className="text-gray-500 mb-8">Select a merchant to view their dashboard</p>
        <div className="space-y-3">
          {merchants.map((m) => (
            <button
              key={m.id}
              onClick={() => navigate(`/merchant/${m.id}`)}
              className="w-full flex items-center justify-between p-4 bg-white border border-gray-200 rounded-xl shadow-sm hover:border-brand-500 hover:shadow transition-all text-left"
            >
              <div>
                <p className="font-semibold text-gray-900">{m.name}</p>
                <p className="text-sm text-gray-400">{m.email}</p>
              </div>
              <span className="text-brand-600 text-sm font-medium">Open →</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

function fmt(paise) {
  return `₹${(paise / 100).toLocaleString("en-IN", { minimumFractionDigits: 2 })}`;
}

export default function BalanceCard({ available, held }) {
  return (
    <div className="grid grid-cols-2 gap-4">
      <div className="bg-white rounded-2xl border border-gray-100 shadow-sm p-6">
        <p className="text-sm text-gray-500 font-medium mb-1">Available Balance</p>
        <p className="text-3xl font-bold text-gray-900">{fmt(available)}</p>
        <p className="text-xs text-gray-400 mt-1">{available.toLocaleString()} paise</p>
      </div>
      <div className="bg-white rounded-2xl border border-gray-100 shadow-sm p-6">
        <p className="text-sm text-gray-500 font-medium mb-1">Held (In-flight)</p>
        <p className="text-3xl font-bold text-amber-500">{fmt(held)}</p>
        <p className="text-xs text-gray-400 mt-1">{held.toLocaleString()} paise</p>
      </div>
    </div>
  );
}

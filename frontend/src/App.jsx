import { Routes, Route, Navigate } from "react-router-dom";
import Dashboard from "./pages/Dashboard";
import MerchantSelect from "./pages/MerchantSelect";

export default function App() {
  return (
    <div className="min-h-screen">
      <Routes>
        <Route path="/" element={<MerchantSelect />} />
        <Route path="/merchant/:merchantId" element={<Dashboard />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </div>
  );
}

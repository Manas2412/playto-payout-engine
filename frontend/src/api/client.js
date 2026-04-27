import axios from "axios";

const BASE_URL = import.meta.env.VITE_API_URL || "/api/v1";

const api = axios.create({ baseURL: BASE_URL });

export const getMerchants = () => api.get("/merchants/");

export const getDashboard = (merchantId) =>
  api.get(`/merchants/${merchantId}/`);

export const createPayout = (merchantId, payload, idempotencyKey) =>
  api.post(`/merchants/${merchantId}/payouts/`, payload, {
    headers: { "Idempotency-Key": idempotencyKey },
  });

export const getPayouts = (merchantId) =>
  api.get(`/merchants/${merchantId}/payouts/list/`);

export const getPayout = (merchantId, payoutId) =>
  api.get(`/merchants/${merchantId}/payouts/${payoutId}/`);

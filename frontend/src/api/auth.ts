import { apiClient } from './client';

export const login = async (username: string, password: string) => {
  const formData = new URLSearchParams();
  formData.append('username', username);
  formData.append('password', password);
  const response = await apiClient.post('/api/auth/login', formData, {
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' }
  });
  return response.data;
};

export const register = async (email: string, password: string) => {
  const response = await apiClient.post('/api/auth/register', { email, password });
  return response.data;
};

export const fetchMe = async () => {
  const response = await apiClient.get('/api/auth/me');
  return response.data;
};

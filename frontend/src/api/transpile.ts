import { apiClient } from './client';

export interface ASTChunk {
  text: string;
  quote: string | null;
}

export interface ASTNode {
  line: number;
  raw: string;
  tokens: ASTChunk[][];
}

export interface TranspileResponse {
  python: string;
  ast: ASTNode[];
  error?: string;
}

export const transpileCode = async (code: string): Promise<TranspileResponse> => {
  const response = await apiClient.post<TranspileResponse>('/api/transpile/', { code });
  return response.data;
};

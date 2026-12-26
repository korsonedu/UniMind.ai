import axios from 'axios';
import { QueryClient } from '@tanstack/react-query';

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30000,
      retry: (attempt, error) => attempt < 1 && !(axios.isAxiosError(error) && error.response?.status === 429),
      refetchIntervalInBackground: false,
    },
  },
});

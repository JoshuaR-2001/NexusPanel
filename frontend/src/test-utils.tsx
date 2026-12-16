/**
 * Test Utilities für React Components
 *
 * Verwendung:
 * import { render, screen } from '../test-utils';
 * render(<MyComponent />);
 */

import type { RenderOptions } from '@testing-library/react';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import type { ReactElement, ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { OrgProvider } from './context/OrgContext';
import { ThemeProvider } from './context/ThemeContext';

interface CustomRenderOptions extends Omit<RenderOptions, 'wrapper'> {
  route?: string;
  initialEntries?: string[];
}

function AllProviders({ children, route = '/' }: { children: ReactNode; route?: string }) {
  return (
    <MemoryRouter initialEntries={[route]}>
      <OrgProvider>
        <ThemeProvider>
          {children}
        </ThemeProvider>
      </OrgProvider>
    </MemoryRouter>
  );
}

const customRender = (
  ui: ReactElement,
  { route = '/', ...options }: CustomRenderOptions = {},
) => render(ui, { wrapper: (props) => <AllProviders {...props} route={route} />, ...options });

// Re-export alles von testing-library
export * from '@testing-library/react';

// Override render mit custom render
export { customRender as render };
export { screen, waitFor, fireEvent };

/**
 * Mock für API-Calls in Tests
 */
export const createApiMock = () => {
  const mockFetch = () =>
    Promise.resolve({ json: () => ({}), ok: true, status: 200 } as Response);
  globalThis.fetch = mockFetch as typeof fetch;
  return { mockFetch };
};

/**
 * Helper für Async-Tests
 */
export const waitForAsync = async (ms: number) => {
  await new Promise((resolve) => setTimeout(resolve, ms));
};

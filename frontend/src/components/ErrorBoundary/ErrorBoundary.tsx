/**
 * React Error Boundary
 * Fängt Render-Fehler in Child-Komponenten und loggt sie
 */

import React, { Component } from 'react';
import type { ErrorInfo, ReactNode } from 'react';
import { ErrorLogger } from '../../services/ErrorLogger';

interface Props {
  children: ReactNode;
  fallback?: ReactNode;
  name: string; // Name der umschlossenen Komponente für Logging
}

interface State {
  hasError: boolean;
  error?: Error;
}

export class ErrorBoundary extends Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo): void {
    // Fehler im ErrorLogger loggen
    ErrorLogger.log({
      level: 'critical',
      type: 'boundary',
      message: `ErrorBoundary "${this.props.name}" hat Fehler gefangen`,
      details: {
        componentName: this.props.name,
        componentStack: errorInfo.componentStack,
      },
      stack: error.stack,
    });

    // State updaten
    this.setState({ error });
  }

  handleRetry = (): void => {
    this.setState({ hasError: false, error: undefined });
  };

  render(): ReactNode {
    if (this.state.hasError) {
      if (this.props.fallback) {
        return this.props.fallback;
      }

      return (
        <div
          style={{
            padding: '16px',
            margin: '16px',
            backgroundColor: '#fef2f2',
            border: '1px solid #ef4444',
            borderRadius: '8px',
          }}
        >
          <h3 style={{ color: '#dc2626', margin: '0 0 8px 0' }}>
            ⚠️ Ein Fehler ist aufgetreten
          </h3>
          <p style={{ margin: '0 0 8px 0', fontSize: '14px' }}>
            <strong>Komponente:</strong> {this.props.name}
          </p>
          {this.state.error && (
            <details style={{ fontSize: '12px', color: '#666' }}>
              <summary>Fehlerdetails anzeigen</summary>
              <pre
                style={{
                  backgroundColor: '#fff',
                  padding: '8px',
                  borderRadius: '4px',
                  overflow: 'auto',
                  marginTop: '8px',
                }}
              >
                {this.state.error.message}
                {this.state.error.stack}
              </pre>
            </details>
          )}
          <button
            onClick={this.handleRetry}
            style={{
              marginTop: '12px',
              padding: '8px 16px',
              backgroundColor: '#dc2626',
              color: 'white',
              border: 'none',
              borderRadius: '4px',
              cursor: 'pointer',
            }}
          >
            Erneut versuchen
          </button>
        </div>
      );
    }

    return this.props.children;
  }
}

/**
 * Higher Order Component für Error Boundaries
 * Verwendung: withErrorBoundary(MyComponent, 'MyComponentName')
 */
export function withErrorBoundary<P extends object>(
  WrappedComponent: React.ComponentType<P>,
  name: string,
  fallback?: ReactNode,
): React.FC<P> {
  return function WithErrorBoundary(props: P) {
    return (
      <ErrorBoundary name={name} fallback={fallback}>
        <WrappedComponent {...props} />
      </ErrorBoundary>
    );
  };
}

/**
 * Hook-basierte Error Boundary Alternative
 * Verwendung in Functional Components mit try/catch Logik
 */
export function useErrorHandler(componentName: string) {
  const handleError = async (error: Error, context?: Record<string, unknown>) => {
    await ErrorLogger.log({
      level: 'error',
      type: 'boundary',
      message: `Fehler in ${componentName}`,
      stack: error.stack,
      details: context,
    });
  };

  return { handleError };
}

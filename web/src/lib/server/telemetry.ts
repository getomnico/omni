import { NodeSDK, tracing } from '@opentelemetry/sdk-node'
import { OTLPTraceExporter } from '@opentelemetry/exporter-trace-otlp-http'
import { resourceFromAttributes } from '@opentelemetry/resources'
import { ATTR_SERVICE_NAME, ATTR_SERVICE_VERSION } from '@opentelemetry/semantic-conventions'
import { getNodeAutoInstrumentations } from '@opentelemetry/auto-instrumentations-node'
import { SENSITIVE_QUERY_PARAMS } from './redact.js'
import { ulid } from 'ulid'
import {
    propagation,
    trace,
    context,
    SpanKind,
    SpanStatusCode,
    type Span,
} from '@opentelemetry/api'
import type { RequestEvent } from '@sveltejs/kit'

let sdk: NodeSDK | null = null

export function initTelemetry() {
    const otlpEndpoint = process.env.OTEL_EXPORTER_OTLP_ENDPOINT
    const deploymentId = process.env.OTEL_DEPLOYMENT_ID || ulid()
    const environment = process.env.OTEL_DEPLOYMENT_ENVIRONMENT || 'development'
    const serviceVersion = process.env.SERVICE_VERSION || '0.1.0'

    const resource = resourceFromAttributes({
        [ATTR_SERVICE_NAME]: 'omni-web',
        [ATTR_SERVICE_VERSION]: serviceVersion,
        'deployment.environment': environment,
        'deployment.id': deploymentId,
    })

    // Without an endpoint, spans still get IDs for log correlation but aren't sent anywhere.
    // Leaving the exporter unset would make the SDK send them to localhost.
    const traceConfig = otlpEndpoint
        ? { traceExporter: new OTLPTraceExporter({ url: `${otlpEndpoint}/v1/traces` }) }
        : { spanProcessors: [new tracing.NoopSpanProcessor()] }

    sdk = new NodeSDK({
        resource,
        ...traceConfig,
        instrumentations: [
            getNodeAutoInstrumentations({
                '@opentelemetry/instrumentation-fs': {
                    enabled: false,
                },
                // Replaces the library's default list, so its defaults are kept alongside ours.
                '@opentelemetry/instrumentation-http': {
                    redactedQueryParamsServer: [
                        ...SENSITIVE_QUERY_PARAMS,
                        'Signature',
                        'AWSAccessKeyId',
                        'X-Goog-Signature',
                        'X-Amz-Signature',
                        'X-Amz-Credential',
                        'X-Amz-Security-Token',
                    ],
                },
            }),
        ],
    })

    sdk.start()

    if (otlpEndpoint) {
        console.log(`OpenTelemetry initialized with OTLP endpoint: ${otlpEndpoint}`)
    } else {
        console.log('No OTLP endpoint configured, telemetry will be collected locally only')
    }

    console.log(
        `Telemetry initialized for omni-web (deployment_id=${deploymentId}, environment=${environment})`,
    )

    // Graceful shutdown
    process.on('SIGTERM', async () => {
        try {
            await sdk?.shutdown()
            console.log('Telemetry shut down successfully')
        } catch (error) {
            console.error('Error shutting down telemetry', error)
        } finally {
            process.exit(0)
        }
    })
}

export function getTracer(name: string = 'omni-web') {
    return trace.getTracer(name)
}

export function injectTraceContext(headers: Record<string, string>): Record<string, string> {
    const activeContext = context.active()
    const carrier: Record<string, string> = { ...headers }

    propagation.inject(activeContext, carrier)

    return carrier
}

// HTTP auto-instrumentation doesn't patch the server in the bundled app, so each
// request gets its span here. Outgoing calls made while handling it join its trace.
export function withServerSpan(
    event: RequestEvent,
    handle: () => Promise<Response>,
): Promise<Response> {
    const { method, headers } = event.request
    const parent = propagation.extract(context.active(), Object.fromEntries(headers))

    return getTracer().startActiveSpan(
        `${method} ${event.route.id ?? event.url.pathname}`,
        {
            kind: SpanKind.SERVER,
            attributes: { 'http.request.method': method, 'url.path': event.url.pathname },
        },
        parent,
        async (span) => {
            try {
                const response = await handle()
                span.setAttribute('http.response.status_code', response.status)
                if (response.status >= 500) span.setStatus({ code: SpanStatusCode.ERROR })
                return response
            } catch (error) {
                span.recordException(error as Error)
                throw error
            } finally {
                span.end()
            }
        },
    )
}

export function getRequestId(): string | undefined {
    const span = trace.getActiveSpan()
    if (span) {
        return span.spanContext().traceId
    }
    return undefined
}

export function startSpan(name: string, fn: (span: Span) => Promise<any>) {
    const tracer = getTracer()
    return tracer.startActiveSpan(name, async (span) => {
        try {
            const result = await fn(span)
            span.end()
            return result
        } catch (error) {
            span.recordException(error as Error)
            span.end()
            throw error
        }
    })
}

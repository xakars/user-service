from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import get_settings
from app.utils.logger import get_logger

logger = get_logger(__name__)
settings = get_settings()


def setup_tracing(app: FastAPI, engine: AsyncEngine) -> None:
    if not settings.ENABLE_TRACING:
        return

    provider = TracerProvider(
        resource=Resource.create({
            "service.name": settings.SERVICE_NAME,
            "deployment.environment.name": settings.APP_ENV,
        }),
        sampler=ParentBased(TraceIdRatioBased(settings.TRACING_SAMPLE_RATE)),
    )
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.OTLP_ENDPOINT, insecure=True)),
    )
    trace.set_tracer_provider(provider)

    # пробы k8s и скрейп метрик в трейсы не пишем
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
    # sqlalchemy зафиксирована на 2.0: инструментатор 0.66b2 не поддерживает 2.1
    SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine)

    logger.info("Tracing enabled", otlp_endpoint=settings.OTLP_ENDPOINT)


def shutdown_tracing() -> None:
    # дописать последний батч спанов перед остановкой
    provider = trace.get_tracer_provider()
    if isinstance(provider, TracerProvider):
        provider.shutdown()

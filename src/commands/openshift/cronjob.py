PLUGIN = {'requires': ['OPENSHIFT_CRONJOB'], 'dependencies': ['kubernetes>=30.1.0', 'cron-descriptor>=1.4.5']}

import datetime
import locale
import os
import pathlib

import click
import cron_descriptor
from ruamel.yaml import YAML

from backend.configuration import read_config, check_security
from backend.constants import TableFormat
from commands import gyrobot
from commands.extended_context import ExtendedContext
from commands.openshift.api import KubernetesConnection
from commands.openshift.common import OpenShiftNamespace

if 'OPENSHIFT_CRONJOB' not in os.environ:
    raise ImportError('OPENSHIFT_CRONJOB not found in environment')

yaml = YAML()
REMOVE_CRONJOB_KEYS = ['Containers', 'Images', 'Selector']
_cronjob_config = read_config('OPENSHIFT_CRONJOB')


def _new_get_month_description(self):
    """Generates a description for only the MONTH portion of the expression

    Returns:
        The MONTH description

    """
    month_names_accusative = {
        'Ιανουάριος': 'ν Ιανουάριο',
        'Φεβρουάριος': ' Φεβρουάριο',
        'Μάρτιος': ' Μάρτιο',
        'Απρίλιος': 'ν Απρίλιο',
        'Μάιος': ' Μάιο',
        'Ιούνιος': 'ν Ιούνιο',
        'Ιούλιος': 'ν Ιούλιο',
        'Αύγουστος': 'ν Αύγουστο',
        'Σεπτέμβριος': ' Σεπτέμβριο',
        'Οκτώβριος': 'ν Οκτώβριο',
        'Νοέμβριος': ' Νοέμβριο',
        'Δεκέμβριος': ' Δεκέμβριο',
        'Ιανουαρίου': 'ν Ιανουάριο',
        'Φεβρουαρίου': ' Φεβρουάριο',
        'Μαρτίου': ' Μάρτιο',
        'Απριλίου': 'ν Απρίλιο',
        'Μαΐου': ' Μάιο',
        'Ιουνίου': 'ν Ιούνιο',
        'Ιουλίου': 'ν Ιούλιο',
        'Αυγούστου': 'ν Αύγουστο',
        'Σεπτεμβρίου': ' Σεπτέμβριο',
        'Οκτωβρίου': 'ν Οκτώβριο',
        'Νοεμβρίου': ' Νοέμβριο',
        'Δεκεμβρίου': ' Δεκέμβριο'
    }
    if locale.getlocale()[0] in ['el_GR', 'Greek_Greece']:
        extras = lambda x: month_names_accusative.get(x, x)
    else:
        extras = lambda x: x
    return self.get_segment_description(
        self._expression_parts[4],
        '',
        lambda s: extras(datetime.date(datetime.date.today().year, int(s), 1).strftime("%B")),
        lambda s: self._(", every {0} months").format(s),
        lambda s: self._(", month {0} through month {1}") or self._(", {0} through {1}"),
        lambda s: self._(", only in {0}"),
        lambda s: self._(", month {0} through month {1}") or self._(", {0} through {1}")
    )


def _cron_descriptor_options():
    cron_descriptor_options = cron_descriptor.Options()
    cron_descriptor_options.casing_type = cron_descriptor.CasingTypeEnum.Sentence
    if locale.getlocale()[0] in ['el_GR', 'Greek_Greece']:
        cron_descriptor_options.locale_code = 'el_GR'
        cron_descriptor_options.locale_location = 'locales/cron_descriptor'
    cron_descriptor_options.use_24hour_time_format = True
    return cron_descriptor_options


cron_descriptor.ExpressionDescriptor.get_month_description = _new_get_month_description


def _schedule_description(schedule: str) -> str:
    cron_descriptor_options = _cron_descriptor_options()
    return cron_descriptor.ExpressionDescriptor(schedule, cron_descriptor_options).get_description(
        cron_descriptor.DescriptionTypeEnum.FULL)


@gyrobot.group('cronjob')
@click.pass_context
def cronjob(ctx: ExtendedContext):
    """List, pause/resume or enable/disable the CronJobs of a namespace.

    Table commands accept -f/--format: table (default), markdown, excel or zip_markdown.
    """
    ctx.ensure_object(dict)
    ctx.obj['config'] = _cronjob_config
    ctx.obj['security_text'] = {
        'list': 'list cronjobs',
        'pause': 'pause cronjobs',
        'resume': 'resume cronjobs',
        'disable': 'suspend cronjob',
        'enable': 'enable cronjob'
    }


def _make_cronjob_table(cronjobs):
    return [{
        'Name': job.metadata.name,
        'Suspended': job.spec.suspend,
        'Last Schedule Time': job.status.last_schedule_time,
        'Last Successful Tiome': job.status.last_successful_time,
        'Schedule': _schedule_description(job.spec.schedule),
        'Schedule Raw': job.spec.schedule}
        for job in cronjobs]


@cronjob.command('list')
@click.argument('namespace', type=OpenShiftNamespace(_cronjob_config))
@click.option('-f', '--format', type=TableFormat, default=TableFormat.TABLE)
@click.pass_context
@check_security
def list_cronjobs(ctx: ExtendedContext, namespace: str, table_format: TableFormat):
    """List the CronJobs of NAMESPACE with suspended state, last run times and a readable schedule."""
    with KubernetesConnection(ctx, namespace) as k8s:
        cronjobs = k8s.batch_v1_api.list_namespaced_cron_job(k8s.project_name)

    cronjob_table = _make_cronjob_table(cronjobs.items)
    ctx.chat.send_table(title=f'cronjobs-{namespace}', table=cronjob_table, table_format=table_format)


def _load_cronjob_stack(namespace):
    stack_file = pathlib.Path('data') / f'cronjob-stack-{namespace}.yml'
    if not stack_file.exists():
        return []
    with stack_file.open(mode='r', encoding='utf8') as f:
        suspended_cronjobs_stack = yaml.load(f) or []
    return suspended_cronjobs_stack


def _save_cronjob_stack(namespace, suspended_cronjobs_stack):
    stack_file = pathlib.Path('data') / f'cronjob-stack-{namespace}.yml'
    with stack_file.open(mode='w', encoding='utf8') as f:
        yaml.dump(suspended_cronjobs_stack, f)


def _send_results(ctx, namespace, result, table_format: TableFormat = TableFormat.TABLE):
    cronjob_table = _make_cronjob_table(result)
    if cronjob_table:
        ctx.chat.send_table(title=f'cronjobs-{namespace}', table=cronjob_table, table_format=table_format)
    else:
        ctx.chat.send_text("No cronjobs were modified")


@cronjob.command('pause')
@click.argument('namespace', type=OpenShiftNamespace(_cronjob_config))
@click.option('-f', '--format', type=TableFormat, default=TableFormat.TABLE)
@click.pass_context
@check_security
def pause_cronjob(ctx: ExtendedContext, namespace: str, table_format: TableFormat = TableFormat.TABLE):
    """Suspend every running CronJob of NAMESPACE, remembering which ones were suspended.

    Use "cronjob resume" to re-enable exactly those; CronJobs that were already suspended stay suspended.
    """
    suspended_cronjobs_stack = _load_cronjob_stack(namespace)
    with KubernetesConnection(ctx, namespace) as k8s:
        cronjobs = k8s.batch_v1_api.list_namespaced_cron_job(k8s.project_name)
        suspended_cronjobs = []
        result = []
        for r in cronjobs.items:
            if r.spec.suspend:
                continue
            suspended_cronjobs.append(r.metadata.name)
            result.append(
                k8s.batch_v1_api.patch_namespaced_cron_job(
                    r.metadata.name, k8s.project_name, {'spec': {'suspend': True}}))
    suspended_cronjobs_stack.append(suspended_cronjobs)
    _save_cronjob_stack(namespace, suspended_cronjobs_stack)
    _send_results(ctx, namespace, result, table_format)


@cronjob.command('resume')
@click.argument('namespace', type=OpenShiftNamespace(_cronjob_config))
@click.option('-f', '--format', type=TableFormat, default=TableFormat.TABLE)
@click.pass_context
@check_security
def resume_cronjob(ctx: ExtendedContext, namespace, table_format: TableFormat = TableFormat.TABLE):
    """Re-enable the CronJobs suspended by the most recent "cronjob pause" of NAMESPACE."""
    suspended_cronjobs_stack = _load_cronjob_stack(namespace)
    if len(suspended_cronjobs_stack) == 0:
        ctx.chat.send_text("No cronjobs to resume", is_error=True)
        return
    cronjobs_to_resume = suspended_cronjobs_stack.pop() or []
    result = []
    with KubernetesConnection(ctx, namespace) as k8s:
        for one_cronjob_name in cronjobs_to_resume:
            result.append(
                k8s.batch_v1_api.patch_namespaced_cron_job(
                    one_cronjob_name,
                    k8s.project_name,
                    {'spec': {'suspend': False}}))
    _save_cronjob_stack(namespace, suspended_cronjobs_stack)
    _send_results(ctx, namespace, result, table_format=table_format)


def _enable_disable_cronjob(ctx, namespace, cronjob_name, suspend_status,
                            table_format: TableFormat = TableFormat.TABLE):
    with KubernetesConnection(ctx, namespace) as k8s:
        result = k8s.batch_v1_api.patch_namespaced_cron_job(
            cronjob_name,
            k8s.project_name,
            {'spec': {'suspend': suspend_status}})
    _send_results(ctx, namespace, [result], table_format=table_format)


@cronjob.command("disable")
@click.argument('namespace', type=OpenShiftNamespace(_cronjob_config))
@click.argument('cronjob_name', type=str)
@click.option('-f', '--format', type=TableFormat, default=TableFormat.TABLE)
@click.pass_context
@check_security
def disable(ctx: ExtendedContext, namespace, cronjob_name: str, table_format: TableFormat = TableFormat.TABLE):
    """Suspend one CronJob.

    CRONJOB_NAME is the name of the CronJob in NAMESPACE.
    """
    _enable_disable_cronjob(ctx, namespace, cronjob_name, True, table_format=table_format)


@cronjob.command("enable")
@click.argument('namespace', type=OpenShiftNamespace(_cronjob_config))
@click.argument('cronjob_name', type=str)
@click.option('-f', '--format', type=TableFormat, default=TableFormat.TABLE)
@click.pass_context
@check_security
def enable(ctx: ExtendedContext, namespace, cronjob_name: str, table_format: TableFormat = TableFormat.TABLE):
    """Re-enable one suspended CronJob.

    CRONJOB_NAME is the name of the CronJob in NAMESPACE.
    """
    _enable_disable_cronjob(ctx, namespace, cronjob_name, False, table_format=table_format)

//! The recorder's scheduled task, through Windows' own interface for tasks.

use windows::core::{Interface, BSTR, HRESULT};
use windows::Win32::Foundation::{SYSTEMTIME, VARIANT_BOOL};
use windows::Win32::System::Com::{CoCreateInstance, CoInitializeEx, CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED};
use windows::Win32::System::SystemInformation::GetLocalTime;
use windows::Win32::System::TaskScheduler::{
    IExecAction, IRegisteredTask, ITaskFolder, ITaskService, TaskScheduler, TASK_CREATE_OR_UPDATE, TASK_LOGON_INTERACTIVE_TOKEN,
};
use windows::Win32::System::Variant::VARIANT;

use crate::decide::Task;
use crate::names;

const NOT_FOUND: HRESULT = HRESULT(0x8007_0002_u32 as i32);

pub(crate) fn said(error: windows::core::Error) -> String {
    format!("{} (0x{:08X})", error.message(), error.code().0)
}

/// Let this thread use the interfaces of Windows. Saying so twice does no harm.
pub(crate) fn com() {
    // SAFETY: the call takes no pointer. A thread that was set up in another way keeps that.
    let _ = unsafe { CoInitializeEx(None, COINIT_APARTMENTTHREADED) };
}

/// The folder of Windows that holds the task.
fn tasks() -> windows::core::Result<ITaskFolder> {
    com();
    let nothing = VARIANT::default();
    // SAFETY: plain calls of an interface that Windows made for this thread.
    unsafe {
        let service: ITaskService = CoCreateInstance(&TaskScheduler, None, CLSCTX_INPROC_SERVER)?;
        service.Connect(&nothing, &nothing, &nothing, &nothing)?;
        service.GetFolder(&BSTR::from("\\"))
    }
}

fn find() -> Result<Option<IRegisteredTask>, String> {
    // SAFETY: as above.
    match tasks().and_then(|folder| unsafe { folder.GetTask(&BSTR::from(names::TASK)) }) {
        Ok(task) => Ok(Some(task)),
        Err(e) if e.code() == NOT_FOUND => Ok(None),
        Err(e) => Err(said(e)),
    }
}

fn found() -> Result<IRegisteredTask, String> {
    find()?.ok_or_else(|| "The recorder's task is gone.".into())
}

pub fn read() -> Result<Option<Task>, String> {
    let Some(task) = find()? else { return Ok(None) };
    let (mut program, mut arguments) = (BSTR::new(), BSTR::new());
    // SAFETY: both texts live until the calls are over.
    unsafe {
        // A task that starts no program, or more than one, belongs to somebody else. It then has no name here.
        let actions = task.Definition().and_then(|all| all.Actions()).map_err(said)?;
        if let Ok(action) = actions.get_Item(1).and_then(|action| action.cast::<IExecAction>()) {
            action.Path(&mut program).map_err(said)?;
            action.Arguments(&mut arguments).map_err(said)?;
        }
        Ok(Some(Task { program: program.to_string(), arguments: arguments.to_string(), on: task.Enabled().map_err(said)?.as_bool() }))
    }
}

pub fn turn(on: bool) -> Result<(), String> {
    // SAFETY: a plain call.
    unsafe { found()?.SetEnabled(VARIANT_BOOL::from(on)) }.map_err(said)
}

/// The whole definition of the task, as Windows would export it.
pub fn definition() -> Result<String, String> {
    // SAFETY: a plain call.
    unsafe { found()?.Xml() }.map(|text| text.to_string()).map_err(said)
}

/// Create the task, or replace its definition in one step. Windows takes all of it or nothing.
pub fn put(definition: &str) -> Result<(), String> {
    let nothing = VARIANT::default();
    // SAFETY: plain calls. Without a user, the task belongs to whoever runs this, and needs no password.
    unsafe {
        tasks().and_then(|folder| {
            folder.RegisterTask(
                &BSTR::from(names::TASK),
                &BSTR::from(definition),
                TASK_CREATE_OR_UPDATE.0,
                &nothing,
                &nothing,
                TASK_LOGON_INTERACTIVE_TOKEN,
                &nothing,
            )
        })
    }
    .map(|_| ())
    .map_err(said)
}

pub fn remove() -> Result<(), String> {
    // SAFETY: a plain call.
    unsafe { tasks().and_then(|folder| folder.DeleteTask(&BSTR::from(names::TASK), 0)) }.map_err(said)
}

/// The time on the clock of this PC, as 2027-01-01T22:10:00.
pub fn clock() -> String {
    // SAFETY: the call only returns a value.
    let SYSTEMTIME { wYear, wMonth, wDay, wHour, wMinute, wSecond, .. } = unsafe { GetLocalTime() };
    format!("{wYear:04}-{wMonth:02}-{wDay:02}T{wHour:02}:{wMinute:02}:{wSecond:02}")
}

/// The definition of the task of this copy. Its settings are those of scripts/register-task.ps1, which says why.
/// tests/check_switches.py compares both on GitHub's PC.
pub fn written(program: &str, arguments: &str, folder: &str, from: &str, on: bool) -> String {
    let [program, arguments, folder] = [program, arguments, folder].map(escaped);
    format!(
        r#"<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Agent Resource Monitor: records memory, CPU and GPU by owner. Reads only.</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <StartBoundary>{from}</StartBoundary>
      <Repetition>
        <Interval>PT1M</Interval>
        <StopAtDurationEnd>true</StopAtDurationEnd>
      </Repetition>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
    </Principal>
  </Principals>
  <Settings>
    <Enabled>{on}</Enabled>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT2M</ExecutionTimeLimit>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <Priority>4</Priority>
    <StartWhenAvailable>true</StartWhenAvailable>
    <UseUnifiedSchedulingEngine>true</UseUnifiedSchedulingEngine>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{program}</Command>
      <Arguments>{arguments}</Arguments>
      <WorkingDirectory>{folder}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"#
    )
}

fn escaped(text: &str) -> String {
    text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

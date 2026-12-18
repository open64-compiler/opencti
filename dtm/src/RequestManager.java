// ====================================================================
//
// Copyright (C) 2011, Hewlett-Packard Development Company, L.P.
// All Rights Reserved.
//
// Open64 is free software; you can redistribute it and/or
// modify it under the terms of the GNU General Public License
// as published by the Free Software Foundation; either version 2
// of the License, or (at your option) any later version.
//
// Open64 is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with this program; if not, write to the Free Software
// Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston,
// MA  02110-1301, USA.
//
// ====================================================================
import java.lang.*;
import java.util.*;
import java.net.*;
import java.io.*;

class RequestManager extends Thread
{
   Connection conn;

   RequestManager(Connection con)
   { 
      conn = con;
   }
    
   /*
    * The server accepts the commands from the client
    * and process them.
    */

   public void run()
   {
      Vector decodeVector = new Vector();
      String msg = null;
      boolean wantToCloseConnection = true;

      while ((msg = conn.getNextMessage(decodeVector)) != null) 
      {
         wantToCloseConnection = true;
         if (NativePilot.enabled() && !NativePilot.allows(msg)) {
            conn.send("FAIL", "Unsupported native pilot operation");
            break;
         }
         if (msg.equals("OPENGRP"))
         {
            if (NativePilot.enabled() && !NativePilot.validGroup(decodeVector)) {
               conn.send("FAIL", "Invalid native pilot group");
               break;
            }
            if (dTMServer.isBackground()) {
               conn.send("FAIL", "Server no longer accepting tasks.");
               break;
            }
            
            String userName = (String)decodeVector.get(0);
            User user = User.get(userName);
            if ( user == null ) {
               // if the user has not been registering in dTM server
               // register it now
               Pool defaultPool = Pool.get("Default");
               if ( defaultPool == null ) {
                  conn.send("FAIL","Error: no Default pool in dTM server.");
                  break;
               }
               user = new User(userName, 2, defaultPool);
            }

            TaskGroup group;
            try {
               group = new TaskGroup(conn, decodeVector, user);
            }
            catch (Exception e) {
               conn.send("FAIL", e.toString());
               break;
            }
            conn.send("GRPOPEN");

            // RUN command for each task
            // format: RUN%unit_name
            int taskId = 0;
            msg = conn.getNextMessage(decodeVector);
            LogWriter.log(3, "Got message:" + msg + ":\n");
            while (msg != null && msg.startsWith("RUN"))
            {
               if (NativePilot.enabled() && (!msg.equals("RUN") || taskId != 0
                     || decodeVector.size() != 1 || !NativePilot.UNIT.equals(decodeVector.get(0)))) {
                  conn.send("FAIL", "Native pilot accepts one registered regression unit");
                  conn.close();
                  return;
               }
               String unit = (String)decodeVector.get(0);
                 
               // create a new test object 
               UnitTask task = new UnitTask(++taskId,group,unit,conn);
               group.submitPendingTask(task);
               conn.send("ACCEPT", task.idString());

               // get next task
               msg = conn.getNextMessage(decodeVector);
               LogWriter.log(3, "Got message:" + msg + ":\n");
            }

            if ("CLSGRP".equals(msg) && (!NativePilot.enabled() || taskId == 1)) {
               user.addTaskGroup(group);
               TaskScheduler.addGroup(group);
               if (NativePilot.enabled())
                  conn.send("GRPQUEUED", group.id());
               LogWriter.log("Group "+group.id()+": " + taskId+" task(s) added");
            } else {
               conn.send("FAIL", "No CLSGRP command received");
               break;
            }
         }
         else if (msg.equals("KILL"))
         {
            if (NativePilot.enabled() && (decodeVector.size() != 4
                  || !NativePilot.USER.equals(decodeVector.get(0))
                  || !((String)decodeVector.get(1)).matches("[0-9]{1,9}")
                  || !"1".equals(decodeVector.get(2)))) {
               conn.send("FAIL", "Invalid native pilot cancellation");
               break;
            }
            String userName = (String)decodeVector.get(0);
            int gid = Integer.parseInt((String)decodeVector.get(1));
            int tid = Integer.parseInt((String)decodeVector.get(2));
            TaskGroup group = TaskScheduler.findGroupWith(gid);
            if (group == null) {
               conn.send("MSG", "Group not found for the task.");
               break;
            }
            if (NativePilot.enabled() && !group.workDir().equals(decodeVector.get(3))) {
               conn.send("FAIL", "Cancellation does not match the native pilot workspace");
               break;
            }
            // Admin or web account plays as a supper user (can kill any job)
            if (! (userName.equals(group.user().name())
                   || userName.equals(dTMConfig.webAccount())
                   || userName.equals(dTMConfig.admin()))) {
               conn.send("MSG", "You are not the owner of the task.");
               break;
            }
            if (NativePilot.enabled()) {
               synchronized (group) {
                  if (group.findTask(tid) == null) {
                     conn.send("FAIL", "Native pilot task has already left the queue");
                  } else {
                     LinkedList cancelled = group.terminateTask(tid, UnitTask.KILLED);
                     conn.send("KILLED", gid, tid + Connection.delimit + (cancelled.isEmpty() ? "pending" : "running"));
                  }
               }
               break;
            }
            LinkedList killed = group.terminateTask(tid, UnitTask.KILLED);
            conn.send("KILLED", gid, tid);
            if (Pool.perfPool != null) {
               if (! dTMServer.isBackground()) {
                  // remove PerfTasks from the waiting queue
                  PerfTask.removeTask(false, gid, tid);
                  // remove PerfTasks from the running machines
                  PerfScheduler.killRunningPerfTask(gid, tid);
               } else {
                  Connection sconn = dTMServer.connectServer(dTMConfig.serverPort());
                  if (sconn != null) {
                     sconn.send("BGKILL", (String)decodeVector.get(1),
                                          (String)decodeVector.get(2));
                     sconn.close();
                  }
               }
            }

            // wait for a second to see if all remshs get returned
            try {  sleep(1000); }
            catch ( InterruptedException e ) {}
            Iterator ki = killed.iterator();
            while (ki.hasNext()) {
               UnitTask task = (UnitTask) ki.next();
               if (! task.isRemshKilled()) {
                  task.killProcess();
               }
            }
            break;
         }
         else if (msg.equals("PERFKILL"))
         {
            String user = (String)decodeVector.get(0);
            int tid = Integer.parseInt((String)decodeVector.get(1));
            PerfTask ptask = PerfTask.findTaskWith(tid);
            if (ptask == null) {
               conn.send("MSG", "Task not found in Performance queue.");
               break;
            }
            if (! (ptask.owner().equals(user)
                   || dTMConfig.webAccount().equals(user)
                   || dTMConfig.admin().equals(user))) {
               conn.send("ERR", "You are not the job owner");
               break;
            }
            PerfTask.removeTask(ptask);
            conn.send("MSG", "Task cancelled");
            break;
         }
         else if (msg.equals("BGKILL"))
         {
            int gid = Integer.parseInt((String)decodeVector.get(0));
            int tid = Integer.parseInt((String)decodeVector.get(1));
            PerfTask.removeTask(true, gid, tid);
         }
         else if (msg.equals("INACTIVE"))
         {
            String machName = (String)decodeVector.get(0);
            TestMachine mach = TestMachine.get(machName);
            if ( mach == null ) {
               conn.send("MSG", "Unknown machine: " + machName);
               break;
            }
            int gid = Integer.parseInt((String)decodeVector.get(1));
            int tid = Integer.parseInt((String)decodeVector.get(2));
            UnitTask task = mach.findRunningTask(gid, tid);
            if ( task == null ) {
               conn.send("MSG", "Unknown task " + gid +":"+ tid);
               break;
            }
            task.markInactive();
            break;
         }
         else if (PoolAdmin.handles(msg)) {
            try {
               conn.send(PoolAdmin.apply(msg, decodeVector));
            } catch (IllegalArgumentException error) {
               conn.send("FAIL", error.getMessage());
            }
            break;
         }
         else if (msg.equals("SYSPOOLSUSERS"))
         {
            long querytime = new Date().getTime()/1000;
            conn.send(dTMConfig.dtmHomeDir()
                      + "%" + querytime
                      + "%" + Pool.currentPoolList() 
                      + "%" + User.printUserList());
         }
         else if (msg.equals("DUMPMACHINELIST"))
         {
            conn.send("MACHINELIST", Pool.dumpMachineList());
         }
         else if (msg.equals("DUMPPOOLSTATE"))
         {
            if (NativePilot.enabled() && (decodeVector.size() != 1 || !"Default".equals(decodeVector.get(0)))) {
               conn.send("FAIL", "Native pilot only exposes the Default pool");
               break;
            }
            String poolName = (String)decodeVector.get(0);
            Pool pool = Pool.get(poolName);
            if ( pool == null ) {
               conn.send("MSG", "not found: " + poolName);
            }
            else {
               conn.send("CURPOOLSTATE", pool.dumpPoolState(true));
            }
         }
         else if (msg.equals("DUMPUSERSTATE"))
         {
            String userName = (String)decodeVector.get(0);
            User user = User.get(userName);
            if ( user == null ) {
               conn.send("MSG", "Unknown user: " + userName);
            }
            else {
               conn.send("CURUSERSTATE", user.printUserState());
            }
         }
         else if (msg.equals("DYNAMACHSTATE"))
         {
            // query dynamic status for test machines
            if (Pool.perfPool == null)
               conn.send("NoPerfPool", TestMachine.printDynamicStatus());
            else
               conn.send("PerfPool", TestMachine.printDynamicStatus());
         }
         else if (msg.equals("DEBUG"))
         {
            String component = (String)decodeVector.get(0);
            if (component.equals("level")) {
               int level = Integer.parseInt((String)decodeVector.get(1));
               LogWriter.debugLevel(level);
               conn.send("MSG", "Debug level: " + level);
            }
            else if (component.equals("scheduler")) {
               String value = (String)decodeVector.get(1);
               if (value.equals("on")) {
                  TaskScheduler.debug = true;
                  TaskGroup.debug = true;
                  conn.send("MSG", component+" debug is on");
               } else {
                  TaskScheduler.debug = false;
                  TaskGroup.debug = false;
                  conn.send("MSG", component+" debug is off");
               }
            }
            else if (component.equals("connection")) {
               String value = (String)decodeVector.get(1);
               if (value.equals("on"))
                  Connection.debug = true;
               else
                  Connection.debug = false;
            }
            break;
         }
         else if (msg.equals("RESCHED"))
         {
            // Kill a running submitted task for rescheduling
            int gid = Integer.parseInt((String)decodeVector.get(0));
            int tid = Integer.parseInt((String)decodeVector.get(1));
            TaskGroup group = TaskScheduler.findGroupWith(gid);
            if (group == null) {
               conn.send("MSG", "Unknown task: " + gid + ":" + tid);
            } else {
               LinkedList killed = group.terminateTask(tid, UnitTask.RESCHED);
               conn.send("RESCHED", gid, tid);
               if (Pool.perfPool != null && !dTMServer.isBackground()) {
                  // remove PerfTasks from the waiting queue
                  PerfTask.removeTask(false, gid, tid);
                  // remove PerfTasks from the running machines
                  PerfScheduler.killRunningPerfTask(gid, tid);
               }

               // wait for a second to see if all remshs get returned
               try {  sleep(1000); }
               catch ( InterruptedException e ) {}
               Iterator ki = killed.iterator();
               while (ki.hasNext()) {
                  UnitTask task = (UnitTask) ki.next();
                  if (! task.isRemshKilled()) {
                     task.killProcess();
                  }
               }
            }
         }
         else if (msg.equals("GETLOCK"))
         {
            if (Pool.perfPool == null) {
               conn.send("ERR", "No performance machine pool in dTM server");
               break;
            }
            PerfTask ptask;
            try {
               ptask = new PerfTask(decodeVector, conn);
               ptask.enQueue();
            }
            catch (Exception e) { 
               conn.send("FAIL", e.toString());
               break;
            }
            if (ptask.isUserType()) {
               conn.send("PASS");
            } else {
               wantToCloseConnection = false;
            }
            // A task going into performance queue doesn't change 
            // performance machines state until it grab a lock. Thus
            // no need to call Pool.outputPerfMachineState() here.
            break;
         }
         else if (msg.equals("BGGETLOCK"))
         {
            int gid = Integer.parseInt((String)decodeVector.get(0));
            int tid = Integer.parseInt((String)decodeVector.get(1));
            String machines = (String)decodeVector.get(2);
            TaskGroup group = TaskScheduler.findGroupWith(gid);
            if (group == null) {
               conn.send("FAIL", "Can't find the group on background server");
               break;
            }
            UnitTask unitTask = group.findTask(tid);
            if (unitTask == null) {
               conn.send("FAIL", "Can't find the task on background server");
               break;
            }
            unitTask.markInactive();
            // send information to foreground server
            String info = unitTask.idString();
            conn.send("PASS", ""+group.priority()+"%"+group.user().name()
                             +"%"+info+"%"+group.clearcaseView());
            // send message to TM invoker
            group.conn().send("MSG", "Request lock ("+machines+") for "+info);
            break;
         }
         else if (msg.equals("RELEASELOCK"))
         {
            if (Pool.perfPool == null) {
               conn.send("ERR", "No performance machine pool in dTM server");
               break;
            }
            String machName = (String)decodeVector.get(0);
            String user = (String)decodeVector.get(1);
            TestMachine pmach = Pool.perfPool.getMachine(machName);
            if (pmach == null) {
               conn.send("ERR", "Machine not found: "+machName);
               break;
            }
            PerfTask ptask = pmach.getPerfTask();
            if (ptask == null) {
               conn.send("ERR", "No job running on "+machName);
               break;
            }
            if (! (ptask.owner().equals(user)||dTMConfig.admin().equals(user))) {
               conn.send("ERR", "You are not the job owner");
               break;
            }
            ptask.releaseLock(false, false);
            conn.send("Machine released: " + pmach.name());
            Pool.outputPerfMachineState();
            break;
         }
         else if (msg.equals("BGRELEASELOCK"))
         {
            String machName = (String)decodeVector.get(0);
            String info = (String)decodeVector.get(1);
            StringTokenizer tk = new StringTokenizer(info, ":");
            int gid = Integer.parseInt(tk.nextToken());
            // int tid = Integer.parseInt(tk.nextToken());
            TaskGroup group = TaskScheduler.findGroupWith(gid);
            if (group == null) {
               conn.send("FAIL", "Can't find the group on bachground server");
               break;
            } else {
               // send message to TM invoker
               group.conn().send("MSG", "Release lock on "+machName+" from "+info);
            }
            conn.send("PASS"); 
            break;
         }
         else if (msg.equals("BGLOCKED"))
         {
            String machName = (String)decodeVector.get(0);
            String info = (String)decodeVector.get(1);
            int ptId = Integer.parseInt((String)decodeVector.get(2));
            PerfTask ptask = PerfTask.findTaskWith(ptId);
            if (ptask == null) {
               // reply to the foreground server
               conn.send("FAIL", "Can't find the task on bachground server");
               break;
            }
            // notify getlock command made to this bg server
            ptask.conn().send(machName);
            ptask.conn().close();
            // send message to TM invoker
            ptask.gconn().send("MSG", "Get lock on "+machName+" for "+info);
            PerfTask.removeTask(ptask);
            // send fg server a "PASS"
            conn.send("PASS"); 
            break;
         }
         else if (msg.equals("PERFSTATUS"))
         {
            if (Pool.perfPool == null) {
               conn.send("FAIL", " No performance machine pool");
               break;
            }
            Pool pp = Pool.perfPool;
            if (decodeVector.size() == 0) {
               // machine states with tasks without machine candidates
               conn.send("PERFSTATUS", pp.printPerfString(false),
                                       PerfTask.printToString(false));
               break;
            }
            
            String idleCmd = (String)decodeVector.get(0);
            if (idleCmd == null ||
                ! idleCmd.equals("idlePerfScheduler")) {
               conn.send("FAIL", "Extra argument: " + idleCmd);
               break;
            }
            PerfScheduler.pleaseIdle();
            LogWriter.log("performance task scheduler is idle.");
            // wait for half second to give PerfScheduler some time 
            // to finishes its current schedule cycle
            try { Thread.sleep(500); }
            catch ( InterruptedException e ) {}
            Vector<String> minmaxMachsTasks = new Vector<String>();
            TaskScheduler.getMinMaxGid(minmaxMachsTasks);
            minmaxMachsTasks.add(pp.printPerfString(true));
            minmaxMachsTasks.add(PerfTask.printToString(true));
            // machine states with tasks with machine candidates   
            conn.send("PASS", minmaxMachsTasks);
            break;
         }
         else if (msg.equals("BGSERVERDIE"))
         {
            dTMServer.isBgServerOn = false;
            // The task ids used in BgSever can now be reused
            TaskGroup.setupMinMaxGid("0", "0");
            // remove ALL perftasks that were from background server, if any
            PerfTask.removeTask(true, -1, -1);
         }
         else if (msg.equals("STOPSERVER"))
         {
            Vector testMachState = new Vector();
            Vector perfMachState = new Vector();
            if (dTMServer.bgServerStatus(testMachState, perfMachState)) {
               conn.send("MSG", "There is already a background server alive!");
               conn.send("FAIL", "You can't have two background servers at the same time.");
               break;
            }

            // Switch to the auxiliary port to be a backgroud server
            dTMServer.switchToBackground();
            String serverName = "Server on " + dTMConfig.serverHost() +
                                 ":" + dTMConfig.serverPort();
            String msg1 = serverName + " is no longer accepting tasks.";
            conn.send("MSG", msg1);
            LogWriter.log(msg1);

            // write out machine states
            TestMachine.outputMachineState();
            if (Pool.perfPool != null)
               Pool.outputPerfMachineState();

            String auxName = "Server :" + dTMConfig.currentPort();
            String msg2 = auxName+" is accepting status queries only.";
            conn.send("MSG", msg2);
            LogWriter.log(msg2);
            
            LogWriter.log("Wait for 3 minutes for foreground server"
                           + " to query machine states");
            try { sleep(3*60*1000); }
            catch ( InterruptedException e ) {}

            String msg3 = auxName + " there are pending tasks.";
            while ( TaskScheduler.hasPendingTasks()
                    || PerfTask.queueHasDtmRerunTask() )
            {
               conn.send("MSG", msg3);
               LogWriter.log(msg3);
               try { sleep(30000); }
               catch ( InterruptedException e ) {}
            }
            LogWriter.log(auxName + " there are no more pending tasks.");

            // Stop accepting connections from clients.
            dTMServer.listener.pleaseStop();
            LogWriter.log(auxName + " listener stopped.");

            // Stop monitoring the task queue once all queues are empty.
            TaskScheduler.pleaseStop();
            LogWriter.log(auxName + " task queue monitor stopped.");

            // Stop monitoring the test machine state
            TestMachineMonitor.pleaseStop();
            LogWriter.log(auxName + " test machine monitor stopped.");

            // Stop monitoring the performance machine state
            PerfScheduler.pleaseStop();
            LogWriter.log(auxName + " performance machine monitor stopped.");

            // Stop the main server thread
            dTMServer.pleaseStop();
            LogWriter.log(auxName + " server is now terminated.");

            Connection sconn = dTMServer.connectServer(dTMConfig.serverPort());
            if (sconn != null) {
               sconn.send("BGSERVERDIE");
               sconn.close();
            }
         }
         else {
            conn.send("MSG", "Unknown message: " + msg);
         }

      } // end of while loop
      if (wantToCloseConnection) conn.close();

   } // end of function
}


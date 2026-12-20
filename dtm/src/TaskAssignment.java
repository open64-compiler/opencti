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
class TaskAssignment extends Thread
{
   private UnitTask theTask;
   private TestMachine theMachine;

   TaskAssignment(UnitTask task, TestMachine mach)
   {
      theTask = task;
      theMachine = mach;
      if (ManagedPool.enabled) task.grantGeneration = ManagedPool.generation(mach);
      task.machine(mach);
      mach.addTask(task);
      task.group().markTaskRunning(task);
      if (ManagedPool.enabled) ManagedPool.reserve(task.group().user());
      incTaskCount();
   }

   void launch() {
      try {
         start();
      } catch (RuntimeException | Error failure) {
         try {
            theMachine.removeTask(theTask);
            theTask.machine(null);
            theTask.group().retryTask(theTask);
         } finally {
            if (ManagedPool.enabled) ManagedPool.release(theTask.group().user());
            HostClaim claim = PoolAdmin.claim(theMachine);
            if (claim != null) claim.release(true); // Thread never started.
            decTaskCount();
         }
         throw failure;
      }
   }

   public void run()
   {
      try {
         theTask.runningOn(theMachine);
      } catch (RuntimeException failure) {
         LogWriter.log("Task launch failed", failure);
         theMachine.removeTask(theTask);
         theTask.machine(null);
         theTask.conn().send("FINISH", theTask.idString() + " launch failed");
         theTask.group().removeRunningTask(theTask);
      } finally {
         if (ManagedPool.enabled) ManagedPool.release(theTask.group().user());
         decTaskCount();
      }
   }

   // We replaced "remsh" with our own "dtm_rexec". As a result,
   // we could have thousand of jobs launching at the same time.
   //
   static public final int activeTaskLimit = 1500;
   static private      int taskCount = 0;

   static synchronized boolean reachMaxTaskLimit()
   {
      return (taskCount >= activeTaskLimit);
   }

   static private synchronized void incTaskCount() { ++taskCount; }
   static private synchronized void decTaskCount() { --taskCount; }
   static public                int taskCount()    { return taskCount; }
}

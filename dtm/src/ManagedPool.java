// SPDX-License-Identifier: GPL-2.0-or-later
import java.io.*;
import java.util.*;
import java.util.concurrent.*;

/**
 * Private stdin/stdout adapter for a single Python controller. No socket,
 * host mounts, Classic shell transport or worker credentials in the JVM.
 */
public final class ManagedPool {
   static boolean enabled;
   private static long healthUntil;
   private static final Map<String,Grant> grants = new HashMap<>();
   private static final Map<String,Pool> pools = new HashMap<>();
   private static final Map<String,TaskGroup> jobs = new HashMap<>();
   private static final Map<String,CompletableFuture<Integer>> running = new ConcurrentHashMap<>();
   private static final Queue<String> events = new ConcurrentLinkedQueue<>();
   private static long applied = -1;

   private static class Grant {
      final String host;
      final int cpus, slots;
      final long until, generation;
      final Set<String> membership;
      Grant(String spec, Set<String> names) {
         String[] f = spec.split(":", -1);
         host = PoolAdmin.name(f[0]);
         cpus = Integer.parseInt(f[1]);
         slots = Integer.parseInt(f[2]);
         until = Long.parseLong(f[3]);
         generation = Long.parseLong(f[5]);
         membership = new HashSet<>(Arrays.asList(f[4].split(",")));
         membership.remove("");
         TestMachine old = TestMachine.get(host);
         PoolAdmin.require(cpus > 0 && slots >= 0 && slots <= cpus && names.containsAll(membership)
            && (old == null || old.numberCpus() == cpus), "Invalid worker profile");
      }
   }

   // Called while holding Pool.class, through TaskGroup.taskAssignment.
   static boolean admits(TestMachine machine, int busy) {
      Grant grant = grants.get(machine.name());
      long now = System.currentTimeMillis()/1000;
      return grant != null && busy < grant.slots && now < healthUntil
         && (grant.until == 0 || now < grant.until);
   }

   private static String apply(String[] fields) {
      long revision = Long.parseLong(fields[1]);
      Set<String> names = new HashSet<>(Arrays.asList(fields[2].split(",")));
      for (String name : names) PoolAdmin.name(name);
      PoolAdmin.require(names.contains("Default") && !names.contains("Performance")
         && revision >= applied, "Invalid pool revision");
      Map<String,Grant> next = new LinkedHashMap<>();
      for (int i=3; i<fields.length; ++i) {
         Grant grant = new Grant(fields[i], names);
         PoolAdmin.require(next.put(grant.host, grant) == null, "Duplicate host");
      }
      synchronized (Pool.class) {
         for (String host : grants.keySet())
            if (!next.containsKey(host))
               PoolAdmin.require(!TestMachine.get(host).hasTask(), "Worker busy");
         for (String name : pools.keySet())
            if (!names.contains(name))
               for (TaskGroup group : jobs.values())
                  PoolAdmin.require(!group.references(name), "Pool still referenced");
         for (String host : grants.keySet()) {
            TestMachine machine = TestMachine.get(host);
            if (!next.containsKey(host)) TestMachine.removeMachine(machine);
            else for (Pool pool : new Vector<Pool>(machine.thePool))
               if (!next.get(host).membership.contains(pool.name())) pool.removeMachine(machine);
         }
         for (String name : new HashSet<>(pools.keySet()))
            if (!names.contains(name)) {
               PoolAdmin.require(Pool.removePool(name), "Protected pool");
               pools.remove(name);
            }
         for (String name : names)
            pools.computeIfAbsent(name, key -> new Pool(key, new Vector<TestMachine>()));
         for (Grant grant : next.values()) {
            TestMachine machine = TestMachine.get(grant.host);
            if (machine == null)
               machine = new TestMachine(grant.host, "Linux", "aarch64", "", 0, grant.cpus,
                                         "/tmp", new Vector<String>(Arrays.asList("native")));
            for (String name : grant.membership) pools.get(name).addMachine(machine);
            machine.idlePercentage(100);
         }
         grants.clear();
         grants.putAll(next);
         Pool.revision++;
         applied = revision;
         return "APPLIED%" + applied;
      }
   }

   static long generation(TestMachine machine) {
      return grants.get(machine.name()).generation;
   }

   static void dispatch(UnitTask task, TestMachine machine) {
      String key = task.group().jobname() + "%" + task.idString();
      CompletableFuture<Integer> completion = new CompletableFuture<>();
      running.put(key, completion);
      events.add("START%" + key + "%" + machine.name() + ":" + task.grantGeneration);
      try {
         int status = completion.join();
         events.add("FINISH%" + key + "%" + status);
      } finally {
         running.remove(key);
      }
   }

   private static String command(String[] f) throws Exception {
      switch (f[0]) {
      case "APPLY": return apply(f);
      case "HEALTH":
         synchronized (Pool.class) { healthUntil = Long.parseLong(f[1]); }
         return "OK";
      case "POLL":
         StringJoiner batch = new StringJoiner("|");
         for (String event; (event = events.poll()) != null; ) batch.add(event);
         return "EVENTS%" + batch;
      case "OPENGRP":
         PoolAdmin.require(f.length == 14 && !jobs.containsKey(f[12]), "Invalid group");
         User user = User.get(f[1]);
         if (user == null) user = new User(f[1], 2, Pool.get("Default"));
         Connection stream = new Connection(Writer.nullWriter());
         TaskGroup group = new TaskGroup(stream, new Vector<String>(Arrays.asList(f).subList(1,14)), user);
         jobs.put(f[12], group);
         return "GRPOPEN%" + group.id();
      case "RUN":
         TaskGroup open = jobs.get(f[1]);
         UnitTask task = new UnitTask(Integer.parseInt(f[2]), open, f[3], open.conn());
         open.submitPendingTask(task);
         return "ACCEPT%" + task.idString();
      case "CLSGRP":
         TaskGroup queued = jobs.get(f[1]);
         PoolAdmin.require(queued.hasPendingTask() && !TaskScheduler.theQueue.contains(queued), "Invalid close");
         queued.user().addTaskGroup(queued);
         TaskScheduler.addGroup(queued);
         return "GRPQUEUED%" + queued.id();
      case "COMPLETE":
         CompletableFuture<Integer> future = running.get(f[1] + "%" + f[2]);
         PoolAdmin.require(future != null && future.complete(Integer.parseInt(f[3])), "Unknown allocation");
         return "OK";
      case "KILL":
         jobs.get(f[1]).terminateTask(-1, UnitTask.KILLED);
         return "OK";
      case "DROP":
         TaskGroup done = jobs.get(f[1]);
         if (TaskScheduler.theQueue.contains(done) && !done.finished()) return "BUSY";
         jobs.remove(f[1]);
         return "OK";
      default: throw new IllegalArgumentException("Unknown operation");
      }
   }

   public static void main(String[] args) throws Exception {
      enabled = true;
      LogWriter.initOutputStream(System.err);
      TaskScheduler.launchWait = 50;
      TaskScheduler.createAndRun();
      BufferedReader reader = new BufferedReader(new InputStreamReader(System.in));
      for (String line; (line = reader.readLine()) != null; ) {
         try {
            System.out.println(command(line.split("%", -1)));
         } catch (Exception e) {
            System.out.println("FAIL%" + e.getMessage());
         }
      }
      System.exit(0);
   }
}

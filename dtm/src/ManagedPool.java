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
   private static Set<String> held = new HashSet<>();

   // Atomically prevent new placements and report outstanding work, including
   // assignments whose START event has not reached the controller yet.
   private static String hold(String[] f) {
      synchronized (Pool.class) {
         Set<String> requested = new HashSet<>(Arrays.asList(f).subList(1, f.length));
         PoolAdmin.require(grants.keySet().containsAll(requested), "Unknown reservation host");
         StringJoiner busy = new StringJoiner(",");
         for (String host : requested)
            if (!TestMachine.get(host).theCurrentTaskList.isEmpty()) busy.add(host);
         held = requested;
         return "HELD%" + busy;
      }
   }
   // HOLD prevents a new placement between this check and the grant. An
   // upgrade must be alone. A remote target must be idle, even if its
   // most recent assignment has not yet reached the controller via POLL.
   private static String taskLock(String source, String ticket, String identity, String target) {
      synchronized (Pool.class) {
         TestMachine machine = TestMachine.get(source);
         TestMachine destination = TestMachine.get(target);
         if (!held.contains(target) || machine == null || destination == null
             || !machine.arch().equals(destination.arch())) return "BUSY";
         UnitTask task = assigned(machine, ticket, identity);
         if (task == null) return "BUSY";
         if (!source.equals(target))
            return destination.theCurrentTaskList.isEmpty() ? "IDLE" : "BUSY";
         for (UnitTask other : machine.theCurrentTaskList)
            if (other != task) return "BUSY";
         return "SOLE";
      }
   }

   // Called under Pool.class. Inactive workers have acknowledged a case
   // boundary. They retain their assignment and the user's concurrency charge.
   private static UnitTask assigned(TestMachine machine, String ticket, String identity) {
      CompletableFuture<Integer> result = running.get(ticket + "%" + identity);
      if (result == null || result.isDone()) return null;
      Vector<UnitTask> tasks = new Vector<>(machine.theCurrentTaskList);
      tasks.addAll(machine.theInactiveTaskList);
      for (UnitTask task : tasks)
         if (task.group() == jobs.get(ticket) && task.idString().equals(identity)) return task;
      return null;
   }

   private static String activity(String host, String ticket, String identity, boolean pause) {
      synchronized (Pool.class) {
         TestMachine machine = TestMachine.get(host);
         UnitTask task = machine == null ? null : assigned(machine, ticket, identity);
         if (task == null) return "UNKNOWN";
         boolean inactive = machine.theInactiveTaskList.contains(task);
         if (pause) {
            if (!inactive) {
               if (!machine.theInactiveTaskList.isEmpty()) return "BUSY";
               machine.markInactive(task);
            }
            return "PAUSED";
         }
         if (inactive) {
            TaskGroup group = task.group();
            String owner = group.user().name();
            if (used.getOrDefault(owner, 0) > limits.getOrDefault(owner, 1024)
                  || !group.canResume(machine)) return "BUSY";
            machine.theInactiveTaskList.remove(task);
            machine.addTask(task);
         }
         return "ACTIVE";
      }
   }

   private static final Map<String,Integer> limits = new HashMap<>();
   private static final Map<String,Integer> used = new HashMap<>();

   // Reservations and admission run under Pool.class in TaskGroup.assign.
   static boolean canRun(User user) {
      return used.getOrDefault(user.name(), 0) < limits.getOrDefault(user.name(), 1024);
   }

   static void reserve(User user) {
      used.merge(user.name(), 1, Integer::sum);
   }

   static void release(User user) {
      synchronized (Pool.class) {
         used.compute(user.name(), (key, n) -> n == 1 ? null : n - 1);
      }
   }

   private static class Grant {
      final String host, arch;
      final int cpus, slots, idle;
      final long until, generation, freshUntil;
      final Set<String> membership;
      Grant(String spec, Set<String> names) {
         String[] f = spec.split(":", -1);
         PoolAdmin.require(f.length == 6 || f.length == 8 || f.length == 9, "Invalid machine sample");
         host = PoolAdmin.name(f[0]);
         cpus = Integer.parseInt(f[1]);
         slots = Integer.parseInt(f[2]);
         until = Long.parseLong(f[3]);
         generation = Long.parseLong(f[5]);
         membership = new HashSet<>(Arrays.asList(f[4].split(",")));
         membership.remove("");
         arch = f.length == 9 ? f[8] : "aarch64";
         PoolAdmin.require(arch.equals("aarch64") || arch.equals("x86_64") || arch.equals("riscv64"), "Invalid architecture");
         idle = f.length >= 8 ? Integer.parseInt(f[6]) : 100;
         freshUntil = f.length >= 8 ? Long.parseLong(f[7]) : Long.MAX_VALUE;
         PoolAdmin.require(idle >= 0 && idle <= 100 && freshUntil >= 0, "Invalid machine sample");
         TestMachine old = TestMachine.get(host);
         PoolAdmin.require(old == null || arch.equals(old.arch()), "Worker architecture changed");
         PoolAdmin.require(cpus > 0 && slots >= 0 && slots <= cpus && names.containsAll(membership), "Invalid worker profile");
      }
   }

   // Called while holding Pool.class, through TaskGroup.taskAssignment.
   static boolean admits(TestMachine machine, int busy, int threshold) {
      Grant grant = grants.get(machine.name());
      long now = System.currentTimeMillis()/1000;
      return grant != null && !held.contains(machine.name()) && busy < grant.slots && now < healthUntil
         && now < grant.freshUntil && grant.idle >= threshold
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
               machine = new TestMachine(grant.host, "Linux", grant.arch, "", 0, grant.cpus,
                                         "/tmp", new Vector<String>(Arrays.asList("native")));
            for (String name : grant.membership) pools.get(name).addMachine(machine);
            machine.idlePercentage(grant.idle);
         }
         grants.clear();
         grants.putAll(next);
         Pool.revision++;
         applied = revision;
         return "APPLIED%" + applied;
      }
   }

   static int cores(String host, int initial) {
      synchronized (Pool.class) {
         Grant grant = grants.get(host);
         return grant == null ? initial : grant.cpus;
      }
   }

   static long generation(TestMachine machine) {
      return grants.get(machine.name()).generation;
   }

   static void dispatch(UnitTask task, TestMachine machine) {
      String key = task.group().jobname() + "%" + task.idString();
      CompletableFuture<Integer> completion = new CompletableFuture<>();
      CompletableFuture<Integer> restored = running.putIfAbsent(key, completion);
      if (restored == null)
         events.add("START%" + key + "%" + machine.name() + ":" + task.grantGeneration);
      else
         completion = restored; // Rejoin a live worker without another START.
      try {
         int status = completion.join();
         events.add("FINISH%" + key + "%" + status);
      } finally {
         running.remove(key);
      }
   }

   private static String command(String[] f) throws Exception {
      switch (f[0]) {
      case "VERSION": return "MANAGED%6";
      // An earlier START can still be in flight to the controller. Prove
      // zero admission and zero occupancy together before yielding to Classic.
      case "DRAINED":
         synchronized (Pool.class) {
            for (int i=1; i<f.length; i++) {
               Grant grant = grants.get(f[i]);
               if (grant != null && (grant.slots != 0 || TestMachine.get(f[i]).hasTask()))
                  return "BUSY";
            }
            return "DRAINED";
         }
      case "PAUSE": return activity(f[1], f[2], f[3], true);
      case "RESUME": return activity(f[1], f[2], f[3], false);
      case "HOLD": return hold(f);
      case "SOLE": return taskLock(f[1], f[2], f[3], f[1]);
      case "BORROW": return taskLock(f[1], f[2], f[3], f[4]);
      case "COUNTER":
         PoolAdmin.require(healthUntil == 0 && jobs.isEmpty(), "Restore counter before groups");
         TaskGroup.restoreCounter(Integer.parseInt(f[1]));
         return "OK";
      case "LIMIT":
         int limit = Integer.parseInt(f[2]);
         PoolAdmin.require(limit >= 1 && limit <= 1024, "Invalid user limit");
         synchronized (Pool.class) { limits.put(PoolAdmin.name(f[1]), limit); }
         return "OK";
      case "APPLY": return apply(f);
      case "HEALTH":
         synchronized (Pool.class) { healthUntil = Long.parseLong(f[1]); }
         return "OK";
      case "POLL":
         StringJoiner batch = new StringJoiner("|");
         for (String event; (event = events.poll()) != null; ) batch.add(event);
         return "EVENTS%" + batch;
      case "RESTORE":
      case "OPENGRP":
         boolean restoring = f[0].equals("RESTORE");
         PoolAdmin.require(f.length == (restoring ? 15 : 14) && !jobs.containsKey(f[12]), "Invalid group");
         int priority = Integer.parseInt(f[2]);
         PoolAdmin.require(priority >= 0 && priority <= 9999, "Invalid priority");
         User user = User.get(f[1]);
         if (user == null) user = new User(f[1], priority, Pool.get("Default"));
         Connection stream = new Connection(Writer.nullWriter());
         TaskGroup group = new TaskGroup(stream, new Vector<String>(Arrays.asList(f).subList(1,14)), user,
                                         restoring ? Integer.parseInt(f[14]) : 0);
         jobs.put(f[12], group);
         return "GRPOPEN%" + group.id();
      case "RUN":
         TaskGroup open = jobs.get(f[1]);
         UnitTask task = new UnitTask(Integer.parseInt(f[2]), open, f[3], open.conn());
         open.submitPendingTask(task);
         return "ACCEPT%" + task.idString();
      case "REJOIN": {
         TaskGroup existing = jobs.get(f[1]);
         UnitTask attached = existing.findTask(Integer.parseInt(f[2]));
         TestMachine machine = TestMachine.get(f[3]);
         String key = f[1] + "%" + attached.idString();
         synchronized (Pool.class) {
            PoolAdmin.require(healthUntil == 0 && machine != null && !running.containsKey(key),
                              "Rejoin requires a stopped scheduler");
            running.put(key, new CompletableFuture<Integer>());
            TaskAssignment assignment = new TaskAssignment(attached, machine);
            attached.grantGeneration = Long.parseLong(f[4]);
            assignment.launch();
         }
         return "OK";
      }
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

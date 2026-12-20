// Exercise the real Classic performance queue without site daemons or mail.
import java.io.*;
import java.util.*;

public final class SharedFixture {
   public static void main(String[] args) throws Exception {
      dTMConfig.initConfig(args[0]);
      TestMachine target = TestMachine.get("worker-b");
      new Pool("Performance", new Vector<>(List.of(target)));
      if (PoolAdmin.claim(target) != PoolAdmin.claim(TestMachine.get("worker-a")))
         throw new AssertionError("Aliases must share one claim");
      BufferedReader input = new BufferedReader(new InputStreamReader(System.in));
      PerfTask running = null;
      boolean queued = false;
      System.out.println("FIXTURE ready");
      for (String line; (line = input.readLine()) != null; ) {
         if (line.equals("release")) {
            running.releaseLock(false, false);
            running = null;
            System.out.println("FIXTURE released");
         } else {
            if (!queued) {
               new PerfTask(new Vector<>(List.of("Rerun", target.name(), "5", "5", "2", "local",
                         "fixture", "bench", "None")), new Connection(Writer.nullWriter())).enQueue();
               queued = true;
            }
            running = PerfTask.selectTaskFor(target);
            if (running == null) System.out.println("FIXTURE busy");
            else {
               if (!running.assignPerfMachine(target)) throw new AssertionError("Assignment failed");
               queued = false;
               System.out.println("FIXTURE acquired");
            }
         }
      }
   }
}

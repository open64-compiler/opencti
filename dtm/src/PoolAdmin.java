// SPDX-License-Identifier: GPL-2.0-or-later
import java.util.*;
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/** Signed, single-operation messages on the private Classic connection. */
final class PoolAdmin {
   private static final Map<String,Integer> ARITY = Map.of(
      "ENABLE", 2, "DISABLE", 3, "SETLAUNCH", 2, "CREATEPOOL", 2, "DELETEPOOL", 2,
      "ADDMACHINE", 3, "DETACHMACHINE", 3, "REMOVEMACHINE", 2);
   private static final Map<String, Long> seen = new HashMap<>();

   static boolean handles(String command) { return ARITY.containsKey(command); }

   static void require(boolean ok, String message) {
      if (!ok) throw new IllegalArgumentException(message);
   }

   private static boolean authenticated(String command, Vector<String> args) {
      try {
         String file = System.getenv("DTM_ADMIN_KEY_FILE");
         if (file == null || args.size() != ARITY.get(command) + 3) return false;
         byte[] key = Files.readAllBytes(Paths.get(file));
         if (key.length < 32) return false;
         String signature = args.remove(args.size()-1);
         Mac mac = Mac.getInstance("HmacSHA256");
         mac.init(new SecretKeySpec(key, "HmacSHA256"));
         String message = command + "%" + String.join("%", args);
         byte[] digest = mac.doFinal(message.getBytes(StandardCharsets.UTF_8));
         if (!MessageDigest.isEqual(digest, Base64.getDecoder().decode(signature))) return false;
         String nonce = args.remove(args.size()-1);
         long timestamp = Long.parseLong(args.remove(args.size()-1));
         long now = System.currentTimeMillis()/1000;
         if (timestamp < now-30 || timestamp > now+30) return false;
         seen.values().removeIf(expiry -> expiry < now);
         return seen.putIfAbsent(nonce, timestamp+30) == null;
      } catch (Exception failure) {
         return false;
      }
   }

   static String name(String value) {
      require(value.matches("[A-Za-z0-9][A-Za-z0-9_.-]*"), "Invalid name");
      return value;
   }

   static TestMachine register(String descriptor) {
      String[] fields = descriptor.split(":", -1);
      String host = name(fields[0]);
      TestMachine machine = TestMachine.get(host);
      if (fields.length == 3 && fields[1].equals("frompool")) {
         Pool source = Pool.get(fields[2]);
         require(machine != null && source != null && source.contains(machine), "Unknown source membership");
         require(!machine.isPerfMachine(), "Reserved performance machine");
         return machine;
      }
      require(machine == null || !machine.isUsed(), "Machine already registered");
      if (fields.length == 3 && fields[1].equals("sameas")) {
         TestMachine source = TestMachine.get(fields[2]);
         require(source != null, "Unknown template machine");
         return new TestMachine(host, source);
      }
      require(fields.length >= 7, "Incomplete machine descriptor");
      Vector<String> services = new Vector<>();
      for (int i=7; i<fields.length; i++)
         if (!fields[i].isEmpty()) services.add(fields[i]);
      return new TestMachine(host, fields[1], fields[2], fields[3],
         fields[4].isEmpty() ? -1 : Integer.parseInt(fields[4]),
         fields[5].isEmpty() ? -1 : Integer.parseInt(fields[5]),
         fields[6].isEmpty() ? dTMConfig.defWorkDir() : fields[6],
         services.isEmpty() ? dTMConfig.defservices() : services);
   }

   static String apply(String command, Vector<String> args) {
      synchronized (Pool.class) {
         require(authenticated(command, args), "Expected a signed administrator operation");
         boolean toggle = command.equals("ENABLE") || command.equals("DISABLE");
         String actor = args.get(toggle ? 1 : 0);
         require(actor.equals(dTMConfig.admin()), "You are not the dTM administrator");
         String value = args.get(toggle ? 0 : 1);
         if (command.equals("SETLAUNCH")) {
            String[] parts = value.split(":", -1);
            require(parts.length <= 2, "Expected count[:wait]");
            int count = Integer.parseInt(parts[0]);
            int wait = parts.length == 2 ? Integer.parseInt(parts[1]) : TaskScheduler.launchWait;
            require(count > 0 && wait > 0, "Positive launch settings required");
            TaskScheduler.setLaunchCount(count);
            TaskScheduler.setLaunchWait(wait);
            return "PASS%SETLAUNCH";
         }
         name(value);
         Pool pool = Pool.get(value);
         switch (command) {
         case "CREATEPOOL":
            require(pool == null && !value.equals("Performance"), "Existing or reserved pool");
            new Pool(value, new Vector<TestMachine>());
            break;
         case "DELETEPOOL":
            require(Pool.removePool(value), "Unknown, reserved, referenced or nonempty pool");
            break;
         case "ADDMACHINE":
            require(pool != null && !pool.isPerformance(), "Unknown or reserved pool");
            TestMachine member = register(args.get(2));
            require(!pool.contains(member), "Duplicate membership");
            pool.addMachine(member);
            break;
         default:
            TestMachine machine = TestMachine.get(value);
            require(machine != null && machine.isUsed(), "Unknown machine");
            if (toggle) {
               if (command.equals("ENABLE")) machine.enable();
               else machine.user_disable(actor, args.get(2));
               if (machine.isPerfMachine()) Pool.outputPerfMachineState();
               else TestMachine.outputMachineState();
               return command + "D%" + value;
            }
            require(!machine.isPerfMachine() && !machine.hasTask() && !machine.available(),
                    "Disable and drain the machine first. Performance machines are reserved");
            if (command.equals("DETACHMACHINE")) {
               Pool source = Pool.get(args.get(2));
               require(source != null && source.contains(machine), "Unknown membership");
               require(machine.thePool.size() > 1, "Use global removal for the last membership");
               source.removeMachine(machine);
            } else {
               TestMachine.removeMachine(machine);
            }
         }
         Pool.revision++;
         TestMachine.outputMachineState();
         return "PASS%" + command + "%" + value;
      }
   }
}

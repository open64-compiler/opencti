import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.Vector;

/** Opt-in, loopback-only scheduler lane for the registered native regression pilot. */
final class NativePilot
{
   static final String UNIT = "Regression/NativePilot";
   static final String USER = "opencti-pilot";
   static final String HOST = "127.0.0.1";
   private static Path root;
   private static TestMachine worker;

   static boolean enabled() { return root != null; }

   static void configure(String directory) throws IOException
   {
      Path path = Paths.get(directory);
      if (!path.isAbsolute() || !path.toString().matches("/[a-zA-Z0-9_./-]+")
            || !path.equals(path.toRealPath()) || !Files.isDirectory(path))
         throw new IllegalArgumentException("Native pilot requires a real, absolute private spool directory");
      root = path;
   }

   static void start()
   {
      if (!HOST.equals(dTMConfig.serverHost()) || Pool.perfPool != null
            || TestMachine.allMachines.size() != 1)
         throw new IllegalArgumentException("Native pilot requires one loopback worker and no performance pool");
      worker = TestMachine.allMachines.firstElement();
      if (!HOST.equals(worker.name()) || worker.numberCpus() < 1 || worker.numberCpus() > 4 || Pool.get("Default") == null
            || Pool.get("Default").getMachine(HOST) != worker)
         throw new IllegalArgumentException("Native pilot requires one to four slots in the Default pool on 127.0.0.1");
      Path launcher = Paths.get(dTMConfig.dtmHomeDir(), "bin", "dtm-native-worker");
      if (!launcher.toString().matches("/[a-zA-Z0-9_./-]+") || !Files.isExecutable(launcher))
         throw new IllegalArgumentException("The installed Python worker launcher is unavailable");
      worker.enable();
   }

   static boolean allows(String request)
   {
      return request.equals("OPENGRP") || request.equals("KILL") || request.equals("DUMPPOOLSTATE");
   }

   static boolean validGroup(Vector fields)
   {
      if (fields.size() != 13)
         return false;
      String work = (String)fields.get(10);
      return USER.equals(fields.get(0)) && "2".equals(fields.get(1)) && "Default".equals(fields.get(2))
         && worker.osys().equals(fields.get(3)) && worker.arch().equals(fields.get(4))
         && "null".equals(fields.get(5)) && "0".equals(fields.get(6))
         && (work + "/scheduler.log").equals(fields.get(7))
         && "native".equals(fields.get(8)) && "None".equals(fields.get(9))
         && "1".equals(fields.get(12)) && validWorkspace(work)
         && Paths.get(work).getFileName().toString().equals(fields.get(11));
   }

   private static boolean validWorkspace(String work)
   {
      try {
         Path path = Paths.get(work);
         return root.equals(path.getParent()) && path.getFileName().toString().matches("job-[0-9a-f]{32}")
            && path.equals(path.toRealPath()) && Files.isDirectory(path)
            && Files.isDirectory(path.resolve("TMmsgs"), java.nio.file.LinkOption.NOFOLLOW_LINKS);
      }
      catch (IOException | RuntimeException e) {
         return false;
      }
   }

   static String workerCommand(String work, String task)
   {
      if (!validWorkspace(work) || !task.matches("[0-9]+:1:Regression/NativePilot"))
         throw new IllegalArgumentException("Native pilot can only launch its registered unit");
      return dTMConfig.dtmHomeDir() + "/bin/dtm-native-worker " + root + " " + work + " " + task;
   }
}

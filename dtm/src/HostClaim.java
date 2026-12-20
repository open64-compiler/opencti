// SPDX-License-Identifier: GPL-2.0-or-later
import java.io.IOException;
import java.nio.channels.FileChannel;
import java.nio.file.*;
import java.nio.file.attribute.PosixFilePermissions;
import java.util.UUID;

/** One durable marker per physical host. The managed controller competes
 * with Classic using the same exclusive create. Never steal a stale marker. */
final class HostClaim {
   private final Path path;
   private String token;
   private int users;
   private boolean exclusive;
   private boolean uncertain;

   HostClaim(Path authority, String host) throws IOException {
      Path dir = authority.resolveSibling(authority.getFileName() + ".claims");
      PoolAdmin.require(Files.isDirectory(dir, LinkOption.NOFOLLOW_LINKS)
         && Files.getPosixFilePermissions(dir).equals(PosixFilePermissions.fromString("rwx------")),
         "Expected a private host claims directory: " + dir);
      path = dir.resolve(host);
   }

   synchronized boolean acquire(boolean performance) {
      if (uncertain || exclusive) return false;
      try {
         if (users == 0) {
            String marker = (performance ? "performance " : "classic ") + UUID.randomUUID();
            Files.writeString(path, marker, StandardOpenOption.CREATE_NEW, StandardOpenOption.SYNC);
            try (FileChannel dir = FileChannel.open(path.getParent())) { dir.force(true); }
            token = marker;
            exclusive = performance;
         } else if (performance || !Files.readString(path).equals(token)) {
            return false;
         }
         users++;
         return true;
      } catch (FileAlreadyExistsException busy) {
         return false;
      } catch (IOException failure) {
         LogWriter.log("Cannot claim " + path, failure);
         return false;
      }
   }

   synchronized void release(boolean confirmed) {
      if (!confirmed) {
         uncertain = true;
         LogWriter.log("Unconfirmed Classic return. Retaining " + path);
      }
      if (--users != 0 || uncertain) return;
      try {
         if (!Files.readString(path).equals(token)) throw new IOException("Host claim changed");
         Files.delete(path);
         exclusive = false;
         token = null;
      } catch (IOException failure) {
         uncertain = true;
         LogWriter.log("Cannot release " + path, failure);
      }
   }
}

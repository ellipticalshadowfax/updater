# Read me: keeping this library up to date

This is the guide for the program on this drive, in English and in Spanish. Read it from the top the first time. Sections about what the program shows are word for word the same as the program's own Help button (a test checks that); the sections around them are extra step-by-step detail. Put this file next to the program on the drive.

Esta es la guía del programa de este disco, en inglés y en español. La versión en español empieza más abajo, en "# Español".

# English

## Starting the program

1. Plug the drive into the computer and open it in File Explorer.
2. In the top folder of the drive, double-click Launcher.exe. No administrator password is needed and no black window opens.
3. A window titled My Library opens. It shows the buttons Update online, Add from USB or folder, Make a pack for a friend, My library, Check my drive and Help, and the free space left on the drive.
4. The button at the top that says "Español" switches the program to Spanish. In Spanish it says "English" and switches back.
5. Keep the drive plugged in while the program works. If a screen says "Working... please do not unplug the drive", wait for it to finish.

If Windows shows a blue or white "protected your PC" box the first time, it is because the program is new to that computer. Read what it says; if you trust where the drive came from, choose "More info" and then "Run anyway".

## Connecting to the update server

Only Update online uses the internet. All other buttons work with no connection.

1. Press Update online. The program starts its own copy of Tor, which hides who is asking. It lives on the drive, not on the computer. You see "Connecting to the network" with a percentage that goes from 0 to 100%.
2. The first time, or on a slow connection, this can take a minute or two. Wait; you can press Cancel at any time and nothing is changed.
3. If the direct way is blocked (some schools, offices and countries block Tor), the program tries other ways by itself, one after the other, using bridges: Snowflake, then obfs4, then webtunnel. You do not have to type anything. Each try can take a minute or two, and the percentage starts again. Be patient.
4. If every way fails you see "No connection". Check that the computer is online and try again later. If it still fails, ask the person who gave you the drive for a newer update on a USB stick and use Add from USB or folder: a newer update can bring a fresh list of bridges.
5. Sometimes the main servers cannot be reached but there is a backup server on the ordinary internet. The window "The main update servers could not be reached" then says who can see what. Read it. Press Do not connect to stop, or Connect to go on. Closing the window counts as Do not connect.
6. Sometimes a window titled "A message for you" appears first, with a note from the publisher. Press Got it when you have read it, or Remind me later to see it again next time.

## Step by step: Update online

1. Press Update online and wait for the connection (see above). The window says "Looking for new things..." and the line under it says what the program is doing: first "Connecting to the network" with a percentage, then "Getting the list of what is new..." with a count such as 3 of 12, then "Comparing it with your library...". Cancel is there the whole time.
2. If a newer version of the program itself exists, a question appears before anything is downloaded. See "Updating the program itself" below. Answer it and the update goes on.
3. The window "Choose what to download" opens. At the top you can type in "Search by name" and use the "File type" list (the first choice is "All filetypes") to show one kind of file, for example EPUB. Clear empties the search. Short notes at the top say when the drive was last checked and when its list of files was installed.
4. Tick the boxes of the groups you want. Click the arrow, or press the Right arrow key, to open a group and tick single files. Space ticks or unticks the line you are on. The columns show Name, Size, "On this drive" (for example 12 of 40) and Status. Status is "On your drive", "Will download" or "You removed it".
5. Below the list, "Tick all found" and "Untick all found" act only on the files the search found. If a search finds too many, only the first ones are shown: type more to narrow it down.
6. Look at the bar under the list. It says "Chosen to download: ..." and the free space left. "There is enough room." means you can go on. "This will not fit. You need ... more free space." means you must untick something or press Free up space, and the Download button stays off until it fits.
7. Press Download now. Depending on the update, the screens "New editions of files you have" and "No longer offered" may come first (see "Changes in an update"). Decide on each, then press Continue. After New editions the window says "Checking your choices..." while the program checks that they fit in the free space.
8. Watch the progress. The window says "Downloading... you can leave this running." and the line under it counts what has arrived, for example "Downloading... 340 MB of 1.2 GB". When the download is done the line changes to "Checking the files...", "Getting files ready..." and "Putting things in place...". You can leave it running. Cancel asks first, then stops; what already arrived is kept and the next try carries on from there.
9. At the end you see "All done." with what was added, replaced, moved or set aside. If the update moved files, the button Show what moved lists them.

If a download is interrupted (you pressed Cancel, the connection dropped), press Update online again. Files that already arrived are not fetched again, and a file that was half fetched carries on from where it stopped, so only the rest is fetched.

If some files could not be fetched, the end of the update says so: "3 files could not be fetched. Everything else arrived. Press Update online again to fetch them." Everything else is already on your drive. Press Update online again, later if the connection is poor, and only those files are fetched.

## Normal, Slow and streams

At the bottom of the "Choose what to download" window, next to Download now, you can choose Normal or "Slow (takes longer)". The choice is for this update only and is not saved.

- Normal asks for the files as fast as the connection allows. Below it a Streams choice of 1, 2 or 4 sets how many files are fetched at the same time. It starts at 1 for every update and is not saved. More streams are faster on a slow connection but use more of the server, so use more only when you need them. In one local test (a test Tor service and a stand-in server on one computer, two runs for each setting, with differences of 30 to 40% between runs) 2 streams were about 1.5 times faster than 1, and 4 were not clearly better than 2. Nothing was tested against the real server. The Streams choice is not used in Slow mode and is hidden while Slow is chosen.
- Slow takes much longer. It fetches a larger file in pieces of 32 MiB (at the usual 2 MiB block size) with a pause of 5 to 15 seconds between pieces, and shows "Waiting (slow mode)" with a countdown during each pause. A file of 32 MiB or less is fetched in one piece with no pause, and nothing pauses between files. For large files the pauses alone limit it to about 12 GB an hour. It does not hide which files you ask for (see "What the server can see"). On a backup server it only makes the download take longer.

Whenever Slow is offered, the notes at the top of the "Choose what to download" window (and of the one-screen summary the program shows when there is no list to choose from) include a line with the time Slow mode would take, for example "roughly 3 h 05 min". The line is there whether Normal or Slow is chosen. It is a rough estimate: it adds the pauses and the transfer of the data, and for the transfer it assumes a speed no higher than 100 KB/s, so a fast connection will finish sooner and a poor one later. If the estimate is more than 24 hours, the notes add that the real time is longer still, that Normal is much faster, and that the computer and the drive must stay connected for days.

## Freeing up space

Free up space appears when there is not enough room: in the "Choose what to download" window when your choices do not fit, on the summary and error screens that say there is not enough space or the drive is full, and on the screen that says the changes you ticked will not fit. It is also a button in My library.

1. Press Free up space. A window opens with a list of the sets on the drive: first what the publisher no longer offers, then video, audio, data and books, the biggest first in each kind. Nothing is ticked for you.
2. Open a set with the arrow, or the Right arrow key, to see its folders and files. Click the box in the Remove column, or press Space, to tick. Ticking a set or a folder ticks everything in it. A box with a dash is a folder that is only partly ticked. A set marked "(whole set)" can only be removed as a whole. The search box ("Search by name") finds sets and files, and Clear empties it.
3. The text at the bottom keeps a running total, for example "Ticked: 3.2 GB of the 5.1 GB you need.", with a bar, and tells you when "That is enough." Opened from My library, it shows what you ticked out of everything that can be removed.
4. Remove and Cancel stay at the bottom of the window however small you make it. Remove is grey until you tick something. Press Remove and the program says how many sets will be removed and how much space it frees. Nothing is removed until you confirm. The space is freed right away.
5. Removed things can come back with a later update (they show as "Removed" in My library, and Restore brings them back at the next update).

You can do the same by hand in My library: select a line and press Remove. A set that must stay whole says "This set can only be removed or restored as a whole."

## How the drive is updated

There are three ways to add things to this drive.

- Update online: the program asks the update server for its list, shows you what is new, and downloads only what you choose.
- Add from USB or folder: copies from a stick or from a friend's pack. Nothing goes over the internet.
- Make a pack for a friend: copies things from this drive for someone else.

Every update is checked before anything on your drive changes. If an update stops half way, the next one carries on from where it stopped. If a download is interrupted, Update online fetches only what is still missing. If it says that some files could not be fetched, everything else arrived: press Update online again to fetch them. An update never erases anything: files you tick for deletion are moved to the _Removed folder.

## Choosing what to download

After Update online gets the list, you see everything the publisher offers, in groups. Tick what you want. Open a group to pick single files. "On this drive" shows how many you already have, such as 12 of 40.

Groups marked New were added by the publisher. They are never downloaded unless you tick them.

Use the search box to find a name, and the file type list to show only one kind of file, such as EPUB. The bar shows whether your choices fit in the free space, and Download stays off until they do.

Unticking never deletes anything. To remove things from the drive, use My library.

## Changes in an update

Before downloading, the program may show up to two lists. Afterwards it may show a third.

- New editions: files you have, where the publisher now has a different edition. They start ticked. Ticked files are replaced by the new edition. Unticked files keep the edition you have. A new edition whose row says "Replaces" and names an older file takes the place of that file, which has the same contents: when it is ticked, the older file is moved to the _Removed folder and the new one is put in its place. Unticked, the older file stays and nothing is downloaded for the new one.
- No longer offered: files on your drive that the publisher stopped listing. They start unticked, and all of them stay. Tick a file only if you want it deleted. After you confirm, ticked files are moved to the _Removed folder on this drive. They are not erased.
- Moved: files already on your drive that got new places in the library. They are moved by themselves and nothing is downloaded for them. When it is done, the program tells you how many moved and can show the list.

Each list has a search box and the buttons Tick all and Untick all. When you have searched, the buttons apply to the files found.

When an update replaces, moves or keeps files, it writes a report. Open it with the button Open the report on the All done screen. The report is the file WHAT CHANGED.txt in the _Removed folder, with the newest update at the top. You may delete the _Removed folder by hand to free space; nothing else needs it.

## Check my drive

Check my drive offers four ways to check.

- Quick: looks that every file is there and the right size. It takes seconds. It does not read the files, so it cannot prove they are undamaged.
- Sample: the quick check, plus 5% of the files, picked at random, are read in full. It can find damage, but a damaged file outside that part goes unnoticed, so it cannot prove the drive is undamaged.
- Full: reads every file. This is the only way to prove that every file is undamaged. A big library can take hours.
- Continue the full check: shown when an earlier full check left a record. It is a full check that skips the files already proved and not changed since (same size and date).

Nothing is changed unless you press Repair.

## What the server can see

The update server can see which files you ask for in a session, because the program has to ask for them by name. It cannot see who you are: the usual connection goes through Tor.

The risk is small but real. If someone took over a server and kept logs, they could see that a connection asked for a particular set of files, but never whose connection it was. A small hand-picked set of files stands out more than a request for everything.

Slow mode fetches larger files in pieces with pauses between them. It spreads the traffic out over time and takes much longer. It does not hide which files you ask for.

A backup server on the ordinary internet is different. The program always asks you first and tells you what that server can see.

## Updating the program itself

The program is updated separately from your library. When Update online finds a newer version of the program, it asks you first and downloads nothing unless you say yes. Only an update that comes from the publisher and passes the program's checks is accepted.

The new version is put in place the next time the program starts, so the program offers to restart. If you choose Later, nothing is lost: the update is put in place the next time you open the program.

The old version is kept in the Launcher.previous folder until the new one has started properly twice. If the new version does not start, the old one is put back by itself and the program tells you. If the program will not start at all, run the Restore-Launcher file in the drive's top folder.

Your library and your files are never touched by a program update. If a message says the update was not accepted, check that the date and time of this computer are right. Nothing was changed.

## The privacy cost of choosing files

Choosing only a few files has a small price. The update server sees the list of names you ask for, so a short hand-picked list stands out more than "everything". It never sees who you are. If this worries you, tick more than you need. Slow mode spreads the requests out over time, but it does not hide which files you ask for. Ticking more costs time or space, never safety of your files.

## Check my drive, step by step

1. Press Check my drive. A window lists the ways to check. Quick is chosen at the start.
2. Pick a way and read the sentence under it. Quick proves the files exist and have the right size. Sample reads about 5% of them and can find damage but cannot prove there is none. Full reads every file and is the only one that proves the drive is undamaged. Continue the full check appears only after a full check was stopped; it skips what was already proved.
3. Press Start checking. You see "Checking your files... 12 of 40". Cancel asks first. A full check remembers its work, so you can continue it later.
4. The result is either "Everything is fine" or "Problems found: ... damaged and ... missing". After a Quick or Sample check the result also says it does not prove that no file is damaged. That is normal.
5. If there are problems, press Repair and confirm. Damaged files are kept next to the originals with ".yours" added to their names, and are never deleted. The next update or pack brings back what was damaged or missing, so keep enough free space for it.

## If something goes wrong

Every message says "Nothing was changed" when that is so. In general: unplug the drive, plug it in again, and try again.

- No connection: the internet or Tor could not be reached. Check the connection, try later, or use an update from a USB stick.
- Online update is not ready yet, or Online update not set up: the drive lacks the online files (the access key, the connection program or the server address). Get the drive's online files again.
- The server did not answer properly: try later.
- Date problem: this computer's date or time is wrong, or the update is too old. Fix the clock and try again.
- Do not use this: the update is not genuine. Do not use that copy. Get another from someone you trust.
- Old update, or Program too old: get a newer update or a newer copy of the program.
- This is not an update, or Cannot use this update: parts are missing or damaged. Try another copy.
- Not enough space, or Drive is full: tick fewer files or press Free up space.
- Cannot write to the drive: the drive or its folder is locked or read-only. Check the drive's lock switch.
- Drive not found: the drive was unplugged. Plug it in again.
- Program files missing: the drive lacks files the program needs. Get a fresh copy of the program files.
- Something is in the way: one of your own files or folders sits where the update wants to put something. Move or rename it in the Library folder.
- Library damaged: run Check my drive, or ask for help.
- Stopped: you pressed Cancel. Start again whenever you like.

If the program will not open after a program update: open the top folder of the drive and double-click Restore-Launcher-<version>.bat (the file name has the version number). It puts the previous version back. The file is there only while the old version is still kept. If you cannot find it, the new version has already started well twice and the old version was discarded.

## Where things are on the drive

- Launcher.exe and the folders next to it (_internal and Tor): the program. Do not move them.
- Library: your books and files, in folders by group. Open it to read them with any program.
- Library\_Removed: files you chose to delete in an update. They are moved here, not erased. You can copy them back out.
- Library\.library: the program's own records, including its Tor files. Leave it alone.
- Launcher.staged and Launcher.previous: temporary, during a program update.
- Restore-Launcher-<version>.bat: the rescue file (see above).
- trust.json, online.json and ClientAuth: settings that let the drive check updates and reach the server. Do not delete or share them.

# Español

## Iniciar el programa

1. Conecte el disco al equipo y ábralo en el Explorador de archivos.
2. En la carpeta principal del disco, haga doble clic en Launcher.exe. No pide contraseña de administrador y no se abre ninguna ventana negra.
3. Se abre una ventana llamada Mi biblioteca. Muestra los botones Actualizar por internet, Agregar desde USB o carpeta, Hacer un paquete para un amigo, Mi biblioteca, Revisar mi disco y Ayuda, y el espacio libre que queda en el disco.
4. El botón de arriba que dice "English" cambia el programa a inglés. En inglés dice "Español" y vuelve al español.
5. Mantenga el disco conectado mientras el programa trabaja. Si una pantalla dice "Trabajando... no desconecte el disco", espere a que termine.

Si Windows muestra un cuadro de "protegió su PC" la primera vez, es porque el programa es nuevo en ese equipo. Lea lo que dice; si confía en quien le dio el disco, elija "Más información" y luego "Ejecutar de todas formas".

## Conectarse al servidor de actualizaciones

Solo Actualizar por internet usa internet. Los demás botones funcionan sin conexión.

1. Pulse Actualizar por internet. El programa inicia su propia copia de Tor, que oculta quién pide. Está en el disco, no en el equipo. Verá "Conectando a la red" con un porcentaje de 0 a 100%.
2. La primera vez, o con una conexión lenta, puede tardar uno o dos minutos. Espere; puede pulsar Cancelar cuando quiera y no se cambia nada.
3. Si el camino directo está bloqueado (algunas escuelas, oficinas y países bloquean Tor), el programa prueba solo otros caminos, uno tras otro, con puentes: Snowflake, luego obfs4, luego webtunnel. No tiene que escribir nada. Cada intento puede tardar uno o dos minutos y el porcentaje vuelve a empezar. Tenga paciencia.
4. Si todos los caminos fallan, verá "Sin conexión". Compruebe que el equipo tenga internet e inténtelo más tarde. Si sigue fallando, pida a quien le dio el disco una actualización más nueva en una memoria USB y use Agregar desde USB o carpeta: una actualización nueva puede traer una lista nueva de puentes.
5. A veces no se llega a los servidores principales pero hay un servidor de respaldo en internet normal. La ventana "No se pudo llegar a los servidores principales de actualización" dice entonces quién puede ver qué. Léala. Pulse No conectar para parar, o Conectar para seguir. Cerrar la ventana cuenta como No conectar.
6. A veces aparece primero una ventana "Un mensaje para usted" con una nota del editor. Pulse Entendido cuando la haya leído, o Recordármelo más tarde para verla la próxima vez.

## Paso a paso: Actualizar por internet

1. Pulse Actualizar por internet y espere la conexión (vea arriba). La ventana dice "Buscando novedades..." y la línea de abajo dice qué está haciendo el programa: primero "Conectando a la red" con un porcentaje, luego "Obteniendo la lista de novedades..." con una cuenta como 3 de 12, y luego "Comparándolo con su biblioteca...". Cancelar está ahí todo el tiempo.
2. Si existe una versión más nueva del programa mismo, aparece una pregunta antes de descargar nada. Vea "Actualizar el programa mismo" más abajo. Respóndala y la actualización sigue.
3. Se abre la ventana "Elegir qué descargar". Arriba puede escribir en "Buscar por nombre" y usar la lista "Tipo de archivo" (la primera opción es "Todos los tipos") para ver un solo tipo de archivo, por ejemplo EPUB. Borrar vacía la búsqueda. Unas notas cortas arriba dicen cuándo se revisó el disco por última vez y cuándo se instaló su lista de archivos.
4. Marque las casillas de los grupos que quiera. Haga clic en la flecha, o pulse la flecha derecha, para abrir un grupo y marcar archivos sueltos. La barra espaciadora marca o desmarca la línea en que está. Las columnas muestran Nombre, Tamaño, "En este disco" (por ejemplo 12 de 40) y Estado. El estado es "En su disco", "Se descargará" o "Usted lo quitó".
5. Bajo la lista, "Marcar todo lo encontrado" y "Desmarcar lo encontrado" actúan solo sobre los archivos que halló la búsqueda. Si una búsqueda halla demasiados, solo se muestran los primeros: escriba más para acotar.
6. Mire la barra bajo la lista. Dice "Elegido para descargar: ..." y el espacio libre que queda. "Hay espacio suficiente." significa que puede seguir. "No cabe. Necesita ... más de espacio libre." significa que debe desmarcar algo o pulsar Liberar espacio, y el botón Descargar queda desactivado hasta que quepa.
7. Pulse Descargar ahora. Según la actualización, pueden aparecer antes las pantallas "Ediciones nuevas de archivos que tiene" y "Ya no se ofrecen" (vea "Cambios en una actualización"). Decida en cada una y pulse Continuar. Después de Ediciones nuevas la ventana dice "Revisando sus elecciones..." mientras el programa comprueba que quepan en el espacio libre.
8. Mire el avance. La ventana dice "Descargando... puede dejarlo funcionando." y la línea de abajo cuenta lo que ha llegado, por ejemplo "Descargando... 340 MB de 1,2 GB". Cuando termina la descarga, la línea cambia a "Revisando los archivos...", "Preparando los archivos..." y "Colocando todo en su sitio...". Puede dejarlo en marcha. Cancelar pregunta primero y luego detiene; lo que ya llegó se conserva y el siguiente intento continúa desde ahí.
9. Al final verá "Listo." con lo que se agregó, reemplazó, movió o apartó. Si la actualización movió archivos, el botón Ver qué se movió los muestra.

Si una descarga se interrumpe (pulsó Cancelar, se cortó la conexión), pulse Actualizar por internet otra vez. Los archivos que ya llegaron no se vuelven a pedir, y un archivo que quedó a medias continúa desde donde se quedó, así que solo se pide lo que falta.

Si no se pudieron obtener algunos archivos, el final de la actualización lo dice: "No se pudieron obtener 3 archivos. Todo lo demás llegó. Pulse Actualizar por internet otra vez para obtenerlos." Todo lo demás ya está en su disco. Pulse Actualizar por internet otra vez, más tarde si la conexión es mala, y solo se piden esos archivos.

## Normal, Lento y flujos

Abajo en la ventana "Elegir qué descargar", junto a Descargar ahora, puede elegir Normal o "Lento (tarda más)". La elección vale solo para esta actualización y no se guarda.

- Normal pide los archivos lo más rápido que permita la conexión. Debajo, la opción Flujos de 1, 2 o 4 fija cuántos archivos se piden a la vez. Empieza en 1 en cada actualización y no se guarda. Más flujos van más rápido en una conexión lenta pero usan más recursos del servidor, así que use más solo si lo necesita. En una prueba local (un servicio Tor de prueba y un servidor de imitación en un solo equipo, dos pruebas por cada ajuste, con diferencias de 30 a 40% entre pruebas) 2 flujos fueron cerca de 1,5 veces más rápidos que 1, y 4 no fueron claramente mejores que 2. No se probó nada con el servidor real. La opción Flujos no se usa en el modo Lento y se oculta mientras está elegido Lento.
- Lento tarda mucho más. Pide un archivo grande por partes de 32 MiB (con el tamaño de bloque habitual de 2 MiB), con una pausa de 5 a 15 segundos entre partes, y muestra "Esperando (modo lento)" con una cuenta atrás durante cada pausa. Un archivo de 32 MiB o menos se pide de una sola vez, sin pausa, y no hay pausa entre archivos. En los archivos grandes, solo las pausas lo limitan a unos 12 GB por hora. No oculta qué archivos pide usted (vea "Lo que puede ver el servidor"). En un servidor de respaldo solo hace que la descarga tarde más.

Siempre que se ofrece el modo Lento, las notas de arriba de la ventana "Elegir qué descargar" (y del resumen de una pantalla que el programa muestra cuando no hay lista para elegir) incluyen una línea con el tiempo que tardaría el modo Lento, por ejemplo "aproximadamente 3 h 05 min". La línea está tanto si se elige Normal como Lento. Es una estimación aproximada: suma las pausas y la transferencia de los datos, y para la transferencia supone una velocidad no mayor de 100 KB/s, así que una conexión rápida terminará antes y una mala después. Si la estimación pasa de 24 horas, las notas añaden que el tiempo real será aún mayor, que Normal es mucho más rápido y que el equipo y el disco deben seguir conectados durante días.

## Liberar espacio

Liberar espacio aparece cuando no hay suficiente lugar: en la ventana "Elegir qué descargar" cuando lo que eligió no cabe, en las pantallas de resumen y de error que dicen que no hay espacio suficiente o que el disco está lleno, y en la pantalla que dice que los cambios marcados no caben. También es un botón en Mi biblioteca.

1. Pulse Liberar espacio. Se abre una ventana con una lista de los conjuntos del disco: primero lo que el editor ya no ofrece, luego video, audio, datos y libros, y en cada tipo primero lo más grande. No se marca nada por usted.
2. Abra un conjunto con la flecha, o con la flecha derecha, para ver sus carpetas y archivos. Haga clic en la casilla de la columna Quitar, o pulse Espacio, para marcar. Marcar un conjunto o una carpeta marca todo lo que contiene. Una casilla con un guion es una carpeta marcada solo en parte. Un conjunto marcado "(conjunto completo)" solo se puede quitar completo. El cuadro de búsqueda ("Buscar por nombre") halla conjuntos y archivos, y Borrar lo vacía.
3. El texto de abajo lleva una cuenta, por ejemplo "Marcado: 3,2 GB de los 5,1 GB que necesita.", con una barra, y avisa cuando "Con eso basta." Si se abrió desde Mi biblioteca, muestra lo marcado frente a todo lo que se puede quitar.
4. Quitar y Cancelar quedan abajo en la ventana por pequeña que la ponga. Quitar está gris hasta que marque algo. Pulse Quitar y el programa dice cuántos conjuntos se quitarán y cuánto espacio se libera. No se quita nada hasta que confirme. El espacio se libera de inmediato.
5. Lo quitado puede volver con una actualización posterior (aparece como "Quitado" en Mi biblioteca, y Recuperar lo trae de vuelta en la próxima actualización).

Puede hacer lo mismo a mano en Mi biblioteca: elija una línea y pulse Quitar. Un conjunto que debe quedar entero dice "Este conjunto solo se puede quitar o recuperar completo."

## Cómo se actualiza el disco

Hay tres formas de agregar cosas a este disco.

- Actualizar por internet: el programa pide su lista al servidor de actualizaciones, le muestra qué hay de nuevo y descarga solo lo que usted elija.
- Agregar desde USB o carpeta: copia desde una memoria o desde el paquete de un amigo. No se usa internet.
- Hacer un paquete para un amigo: copia cosas de este disco para otra persona.

Cada actualización se comprueba antes de cambiar algo en su disco. Si una actualización se corta a la mitad, la siguiente continúa desde donde quedó. Si una descarga se interrumpe, Actualizar por internet solo pide lo que aún falta. Si dice que no se pudieron obtener algunos archivos, todo lo demás llegó: pulse Actualizar por internet otra vez para obtenerlos. Una actualización nunca borra nada: los archivos que usted marque para quitar pasan a la carpeta _Removed.

## Elegir qué descargar

Cuando Actualizar por internet obtiene la lista, ve todo lo que ofrece el editor, en grupos. Marque lo que quiera. Abra un grupo para elegir archivos sueltos. "En este disco" muestra cuántos ya tiene, por ejemplo 12 de 40.

Los grupos marcados como Nuevo los agregó el editor. Nunca se descargan a menos que usted los marque.

Use el cuadro de búsqueda para encontrar un nombre, y la lista de tipos de archivo para ver solo un tipo, como EPUB. La barra muestra si lo que eligió cabe en el espacio libre, y Descargar queda desactivado hasta que quepa.

Desmarcar nunca borra nada. Para quitar cosas del disco, use Mi biblioteca.

## Cambios en una actualización

Antes de descargar, el programa puede mostrar hasta dos listas. Después puede mostrar una tercera.

- Ediciones nuevas: archivos que usted tiene y de los que el editor ahora tiene otra edición. Empiezan marcados. Los marcados se reemplazan por la edición nueva. Los desmarcados conservan la edición que tiene. Una edición nueva cuya fila dice «Reemplaza a» y nombra un archivo anterior ocupa el lugar de ese archivo, que tiene el mismo contenido: si queda marcada, el archivo anterior se mueve a la carpeta _Removed y la nueva queda en su lugar. Desmarcada, el archivo anterior se queda y no se descarga nada para la nueva.
- Ya no se ofrecen: archivos de su disco que el editor dejó de listar. Empiezan sin marcar y todos se quedan. Marque un archivo solo si quiere quitarlo. Cuando usted confirme, los marcados pasan a la carpeta _Removed de este disco. No se borran.
- Movidos: archivos que ya estaban en su disco y recibieron otro lugar en la biblioteca. Se mueven solos y no se descarga nada para ellos. Al terminar, el programa le dice cuántos se movieron y puede mostrar la lista.

Cada lista tiene un cuadro de búsqueda y los botones Marcar todo y Desmarcar todo. Si ha buscado, los botones se aplican a los archivos encontrados.

Cuando una actualización reemplaza, mueve o conserva archivos, escribe un informe. Ábralo con el botón Ver el informe en la pantalla Listo. El informe es el archivo WHAT CHANGED.txt de la carpeta _Removed, con la actualización más reciente arriba. Puede borrar la carpeta _Removed a mano para liberar espacio; nada más la necesita.

## Revisar mi disco

Revisar mi disco ofrece cuatro formas de revisar.

- Rápida: comprueba que cada archivo esté y tenga el tamaño correcto. Tarda segundos. No lee los archivos, así que no puede demostrar que estén sin daño.
- Por muestreo: la revisión rápida, y además se leen completos el 5% de los archivos, elegidos al azar. Puede encontrar daños, pero un archivo dañado fuera de esa parte pasa inadvertido, así que no puede demostrar que el disco esté sin daño.
- Completa: lee todos los archivos. Es la única forma de demostrar que ningún archivo está dañado. Una biblioteca grande puede tardar horas.
- Continuar la completa: aparece cuando una revisión completa anterior dejó un registro. Es una revisión completa que omite los archivos ya comprobados y sin cambios desde entonces (mismo tamaño y fecha).

No se cambia nada a menos que usted pulse Reparar.

## Lo que puede ver el servidor

El servidor de actualizaciones puede ver qué archivos pide usted en una sesión, porque el programa tiene que pedirlos por su nombre. No puede ver quién es usted: la conexión habitual pasa por Tor.

El riesgo es pequeño pero real. Si alguien se apoderara de un servidor y guardara registros, podría ver que una conexión pidió un conjunto concreto de archivos, pero nunca de quién era esa conexión. Un conjunto pequeño de archivos elegidos a mano destaca más que pedirlo todo.

El modo lento pide los archivos más grandes en trozos, con pausas entre ellos. Reparte el tráfico en el tiempo y tarda mucho más. No oculta qué archivos pide usted.

Un servidor de respaldo en internet normal es distinto. El programa siempre le pregunta antes y le dice qué puede ver ese servidor.

## Actualizar el programa mismo

El programa se actualiza aparte de su biblioteca. Cuando Actualizar por internet encuentra una versión más nueva del programa, primero le pregunta y no descarga nada si usted no dice que sí. Solo se acepta una actualización que viene del editor y pasa las comprobaciones del programa.

La versión nueva se instala la próxima vez que se inicia el programa, así que el programa le ofrece reiniciar. Si elige Más tarde, no se pierde nada: la actualización se instala la próxima vez que abra el programa.

La versión anterior se conserva en la carpeta Launcher.previous hasta que la nueva haya iniciado bien dos veces. Si la versión nueva no inicia, la anterior se vuelve a poner sola y el programa se lo dice. Si el programa no inicia en absoluto, ejecute el archivo Restore-Launcher de la carpeta principal del disco.

Una actualización del programa nunca toca su biblioteca ni sus archivos. Si un mensaje dice que la actualización no se aceptó, compruebe que la fecha y la hora de este equipo sean correctas. No se cambió nada.

## El costo en privacidad de elegir archivos

Elegir pocos archivos tiene un precio pequeño. El servidor de actualizaciones ve la lista de nombres que usted pide, así que una lista corta elegida a mano destaca más que "todo". Nunca ve quién es usted. Si esto le preocupa, marque más de lo que necesita. El modo lento reparte las peticiones en el tiempo, pero no oculta qué archivos pide usted. Marcar más cuesta tiempo o espacio, nunca la seguridad de sus archivos.

## Revisar mi disco, paso a paso

1. Pulse Revisar mi disco. Una ventana muestra las formas de revisar. Al empezar está elegida Rápida.
2. Elija una forma y lea la frase de abajo. Rápida demuestra que los archivos existen y tienen el tamaño correcto. Por muestreo lee cerca del 5% y puede encontrar daños, pero no demuestra que no haya. Completa lee todos los archivos y es la única que demuestra que el disco está sin daño. Continuar la completa aparece solo después de que se detuvo una revisión completa; omite lo ya comprobado.
3. Pulse Empezar a revisar. Verá "Revisando sus archivos... 12 de 40". Cancelar pregunta primero. Una revisión completa recuerda su trabajo, así que puede continuarla después.
4. El resultado es "Todo está bien" o "Se encontraron problemas: ... dañados y ... faltantes". Tras una revisión Rápida o Por muestreo, el resultado además dice que no demuestra que ningún archivo esté dañado. Es normal.
5. Si hay problemas, pulse Reparar y confirme. Los archivos dañados se guardan junto a los originales con ".yours" añadido al nombre y nunca se borran. La próxima actualización o paquete trae de vuelta lo dañado o faltante, así que deje espacio libre suficiente.

## Si algo sale mal

Cada mensaje dice "No se cambió nada" cuando es así. En general: desconecte el disco, vuelva a conectarlo e inténtelo de nuevo.

- Sin conexión: no se pudo llegar a internet o a Tor. Compruebe la conexión, inténtelo más tarde o use una actualización de una memoria USB.
- La actualización por internet todavía no está lista, o Actualización por internet sin configurar: al disco le faltan los archivos en línea (la llave de acceso, el programa de conexión o la dirección del servidor). Consiga de nuevo los archivos en línea del disco.
- El servidor no respondió bien: inténtelo más tarde.
- Problema con la fecha: la fecha o la hora de este equipo está mal, o la actualización es demasiado vieja. Corrija el reloj e inténtelo de nuevo.
- No use esto: la actualización no es genuina. No use esa copia. Consiga otra de alguien de confianza.
- Actualización antigua, o Programa demasiado antiguo: consiga una actualización más nueva o una copia más nueva del programa.
- Esto no es una actualización, o No se puede usar esta actualización: faltan partes o están dañadas. Pruebe otra copia.
- No hay espacio suficiente, o El disco está lleno: marque menos archivos o pulse Liberar espacio.
- No se puede escribir en el disco: el disco o su carpeta está bloqueado o es de solo lectura. Revise el interruptor de bloqueo del disco.
- No se encuentra el disco: se desconectó el disco. Vuelva a conectarlo.
- Faltan archivos del programa: al disco le faltan archivos que el programa necesita. Consiga una copia nueva de los archivos del programa.
- Hay algo en el camino: un archivo o carpeta suyo está donde la actualización quiere poner algo. Muévalo o cámbiele el nombre en la carpeta Library.
- Biblioteca dañada: ejecute Revisar mi disco o pida ayuda.
- Detenido: usted pulsó Cancelar. Empiece de nuevo cuando quiera.

Si el programa no abre después de una actualización del programa: abra la carpeta principal del disco y haga doble clic en Restore-Launcher-<versión>.bat (el nombre del archivo lleva el número de versión). Vuelve a poner la versión anterior. El archivo solo está mientras se conserva la versión anterior. Si no lo encuentra, la versión nueva ya inició bien dos veces y la anterior se descartó.

## Dónde está cada cosa en el disco

- Launcher.exe y las carpetas junto a él (_internal y Tor): el programa. No las mueva.
- Library: sus libros y archivos, en carpetas por grupo. Ábrala para leerlos con cualquier programa.
- Library\_Removed: archivos que usted eligió quitar en una actualización. Se mueven aquí, no se borran. Puede copiarlos de vuelta.
- Library\.library: los registros propios del programa, incluidos sus archivos de Tor. No la toque.
- Launcher.staged y Launcher.previous: temporales, durante una actualización del programa.
- Restore-Launcher-<versión>.bat: el archivo de rescate (vea arriba).
- trust.json, online.json y ClientAuth: ajustes que permiten al disco comprobar las actualizaciones y llegar al servidor. No los borre ni los comparta.

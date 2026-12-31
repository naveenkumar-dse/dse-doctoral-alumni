'use strict';
// Only the fragment identifying a directory page or profile travels with a bookmark.
const destination = new URL('https://dse-alumni-project.github.io/');
destination.hash = location.hash;
location.replace(destination.href);
